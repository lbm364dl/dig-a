"""R56: a page read as blocks with roles, and every figure as an element of its own.

`dig-a read SLUG/pN --as text --blocks` (and `reread … --blocks`) asks a vision model for the page's printed blocks in reading order,
each with a role (running-head, heading, paragraph, display, example, answer, …), its text with markup (displays as `$$…\\tag{n}$$`)
and its box, and for every figure: number, caption, box, a sentence on what it shows, and its lettering (the labels printed in it,
each with a box). The text element's rows are the blocks (b001 …, `role` and `box` on each row of the reading); each figure is an
element `figNN` of kind `figure` whose rows are its caption and its labels and whose reading carries `figure` {number, caption,
shows, box}. Boxes the model returns are kept as the rows' boxes (`row_boxes`); `lines.py` places every row and printed line on the
scan from the OCR words, which wins where it finds them.

`text_view` gives the viewer an element's `text`: roles, groups of displayed lines with their equation numbers, the equations,
the references in the running text (Eq. (3), Fig. 41, Art. 62) resolved to their target, and a figure's description.
"""
from __future__ import annotations

import json
import os
import re

from . import lib, markup, readers
from .element import Element

VERSION = "blocks-6"      # 4: every recorded part of the page named to the model
_V3 = "blocks-3"      # 3: groups (the page's own nesting, as read); a table is one block in its place
PART = "▦"            # the text of a block that is another part of the page (a table): the part holds its content
ROLES = ("running-head", "page-number", "heading", "paragraph", "display", "example", "answer", "list-item", "footnote",
         "caption", "signature", "table", "other")
_ROLE_ALIAS = {"header": "running-head", "running head": "running-head", "title": "heading", "section-heading": "heading",
               "equation": "display", "formula": "display", "problem": "example", "exercise": "example", "text": "paragraph",
               "page number": "page-number", "note": "footnote", "list": "list-item"}

PROMPT = readers.TEXT_RULES + "{MARKUP}" + """
Read this page as its printed blocks and return only JSON:
{"blocks": [{"role": "...", "text": "...", "box_2d": [ymin, xmin, ymax, xmax]},
            {"role": "group", "label": "...", "box_2d": [...], "blocks": [ ...blocks, or groups again... ]}],
 "figures": [{"number": "41", "caption": "Fig. 41.", "box_2d": [...], "caption_box_2d": [...], "shows": "...",
              "labels": [{"text": "A", "box_2d": [...]}]}],
 "notes": "..."}
"blocks" in the order a reader reads the page.
The page's own build is given by groups: wherever the page puts blocks together as one thing, give a block of role "group" with a
"label" in your own few words for what it is (as the page shows it: "left column", "right column", "article: FOOD", "boxed note",
"table 12 with its notes", "sidebar"), its box, and its "blocks" inside it in reading order. Groups may hold groups, as deep as the
page goes; a page that is one plain run of blocks has none. Do not invent groups the page does not show.
A table is ONE block of role table, in its place among the others (inside its group, between the blocks it stands between). If it
is one of the page's recorded parts (listed below, when there are any) its "text" is only its printed title or a few words, since
that part holds its figures. If it is none of them, nothing else holds it: give it whole in "text", one printed row per line, the
cells of a row separated by " | ", every figure as printed. Only the cells of such a table follow the rules for cells: a number's
thousands groups without the gap (2 496 -> 2496), an empty cell left empty, a printed dash or dots standing for a value written "-".
"role" is one of: running-head (the title line at the top of the page), page-number,
heading (the title of a chapter, section or numbered article: its own block, also when the paragraph runs on after it on the same line),
paragraph, display (a formula set on a line of its own: ONE block per printed line, written $$...$$, its printed equation number as
\\tag{n} inside it, never as text), example (a numbered problem or exercise), answer (Ans. ...), list-item, footnote, caption (a caption
that belongs to no figure), signature (a printer's mark at the foot of the page), table, other.
A paragraph is one block: its printed lines joined with spaces, a word broken at a line's end joined again (the break's hyphen
dropped; a hyphen the word has anyway, as in "bond-holders", kept). Every other character stays as printed: ":—" is never ":-".
Formulae inside running text are $...$ (LaTeX: \\alpha, \\sin, \\frac{a}{b}); a letter printed in italics as a quantity (x, A, a) is $x$.
A picture printed inside a block's text (a drawn character form, a seal, a symbol: no character of the type writes it) is ▣ in the
text where it stands, and its box goes in that block's "pictures": [{"box_2d": [...], "shows": "a few words"}], one per ▣, in order.
Every figure (drawing, diagram, picture) goes in "figures", never in "blocks": its number as printed ("41"), its caption as printed,
its box, one plain English sentence on what it shows, and every letter, number or symbol printed inside it (its lettering), each with
its box. Text printed beside a figure stays in "blocks".
"box_2d" is where the block is on this image: [ymin, xmin, ymax, xmax], each in thousandths of the image's height or width (0-1000)."""


def held_parts(rd: dict) -> list[tuple[str, str | None]]:
    """[(row, element ref or None)] for the blocks of a blocks reading that are other parts of the page, in the order read."""
    return [(r["id"], r.get("part")) for r in (rd or {}).get("rows") or [] if r.get("role") == "table" or r.get("part")]


def build_said(st: dict, base: dict) -> dict[str, dict]:
    """{row: {role, part, part_rows, path}} of a text read as blocks: what the base reading gave each block, under what an agent said of
    it since (`dig-a block`: st['struct']; `dig-a role`: st['roles']). `path` is the groups the block stands in ([{label, box}]) or None;
    `part` the element the block is (another part of the page) or None, with `part_rows` the rows of it the block names, or None."""
    extra = {r["id"]: r for r in (base or {}).get("rows") or []}
    said = st.get("struct") or {}
    out = {}
    for r in st["rows"]:
        x = {**(extra.get(r) or {}), **said.get(r, {})}
        if "path" in said.get(r, {}):
            x["path"] = [{"label": g, "box": None} if isinstance(g, str) else g for g in said[r]["path"] or []]
            x.pop("column", None)
        path = x["path"] if x.get("path") else [{"label": f"column {x['column']}", "box": None}] if x.get("column") else None
        prows = (x.get("part_rows") or None) if x.get("part") else None
        if prows and not ({"part", "part_rows"} & set(said.get(r, {}))):
            # the reading's lines of a part stand where the model was shown them (`read` names a part's lines only when it is a few
            # lines of text); a run it gave for a table of figures, or lines the part did not have, is its guess (R104): the part whole
            shown = _lines_shown(base, x["part"])
            prows = prows if shown is None else [p for p in prows if p in shown] or None
        out[r] = {"role": (st["roles"].get(r) or {}).get("role") or x.get("role") or ("table" if x.get("part") else "paragraph"),
                  "part": x.get("part") or None, "part_rows": prows, "path": path}
    first: dict = {}                     # a part the reading names whole in several blocks stands once, in the groups they all stand in
    for r, b in out.items():
        if not b["part"] or b["part_rows"] or (said.get(r) or {}).keys() & {"part", "path"}:
            continue
        if b["part"] in first:
            k = out[first[b["part"]]]
            n = 0
            while n < min(len(k["path"] or []), len(b["path"] or [])) and k["path"][n].get("label") == b["path"][n].get("label"):
                n += 1
            k["path"] = (k["path"] or [])[:n] or None
        else:
            first[b["part"]] = r
    return out


def unplaced_lines(st: dict, base: dict) -> list[dict]:
    """Lines of a part that a page's build places line by line and leaves out: [{part, rows, after}] for each part some block names
    lines of and no block names whole, with its lines no block names (in the part's order), and `after` the block naming the line just
    before them (None: they come first). Each such line is printed on the page and stands nowhere in the build (R104)."""
    said = build_said(st, base)
    named: dict = {}
    whole: set = set()
    for r, b in said.items():
        if b["part"]:
            if b["part_rows"]:
                for x in b["part_rows"]:
                    named.setdefault(b["part"], {}).setdefault(x, r)
            else:
                whole.add(b["part"])
    out = []
    for part, by_row in named.items():
        if part in whole:
            continue
        try:
            order = list(Element(lib.Ref.parse(part)).state()["rows"])
        except Exception:          # noqa: BLE001
            continue
        left, after = [], None
        for x in order:
            if x in by_row:
                after = by_row[x]
            else:
                left.append(x)
        if left:
            first = order.index(left[0])
            before = next((by_row[x] for x in reversed(order[:first]) if x in by_row), None)
            out.append({"part": part, "rows": left, "after": before})
    return out


_SHOWN: dict = {}


def _lines_shown(base: dict, part: str) -> set | None:
    """The lines of `part` the build reading `base` named to the model: as the reading recorded them (`lines_named`, since R104), or,
    for a reading made before, as `read` named them then: the part as it stood when the reading was made, if `lines_named` held. None: the
    part is not recorded (nothing to judge the reading's lines by)."""
    m = (base or {}).get("method") or {}
    name = str(part).rsplit("/", 1)[-1]
    if isinstance(m.get("lines_named"), dict):
        return set(m["lines_named"].get(name) or ())
    key = (str(lib.home()), part, (base or {}).get("made"), str(m.get("hint") or ""))     # one library's part is not another's
    if key not in _SHOWN:
        try:
            el = Element(lib.Ref.parse(part))
            if not el.exists():
                return None
            made = (base or {}).get("made")
            st = el.state(events=[e for e in el.events() if not made or str(e.get("at") or "") <= made])
            _SHOWN[key] = (set(st["rows"]) if st.get("kind") and lines_named(el, st) else set()) | (hint_rows(m.get("hint")) & set(st["rows"]))
        except Exception:          # noqa: BLE001
            _SHOWN[key] = set()
    return _SHOWN[key]


def hint_rows(hint) -> set:
    """The line ids an agent's hint names ('its notes footnotes r001-r009', 'head/r002'): lines the model was told of."""
    out: set = set()
    for a_, b_ in re.findall(r"\b([a-z]{1,2}\d{3})(?:\s*[-–]\s*([a-z]{1,2}\d{3}))?\b", str(hint or "")):
        out.update(part_spec("x/" + (f"{a_}-{b_}" if b_ else a_))[1] or ())
    return out


def rows_spec(rows: list[str]) -> str:
    """Rows as `block --part` takes them (part_spec): a run of consecutive ids written first-last ('r003-r021'), others by ','."""
    out: list[list[str]] = []
    for r in rows:
        m = re.fullmatch(r"([a-z]+)(\d+)", str(r))
        p = re.fullmatch(r"([a-z]+)(\d+)", out[-1][-1]) if out else None
        if m and p and m.group(1) == p.group(1) and len(m.group(2)) == len(p.group(2)) and int(m.group(2)) == int(p.group(2)) + 1:
            out[-1].append(str(r))
        else:
            out.append([str(r)])
    return ",".join(g[0] if len(g) == 1 else f"{g[0]}-{g[-1]}" for g in out)


def build_line(b: dict, here: str | None = None) -> str:
    """One block of the page's build as `show` prints it beside the block: its role, the part it is with the part's rows as
    `dig-a block --part` takes them (head/r001,r002; the part's name alone on the page `here`, SLUG/pN), its groups."""
    part = str(b.get("part") or "")
    if here and part.startswith(here + "/"):
        part = part[len(here) + 1:]
    groups = " > ".join(str(g.get("label") if isinstance(g, dict) else g) for g in b.get("path") or [])
    return (f"{b.get('role') or '?'}" + (f": part {part}" + ("/" + rows_spec(b["part_rows"]) if b.get("part_rows") else "") if part else "")
            + (f" (in {groups})" if groups else ""))


def is_blocks_reading(rd: dict) -> bool:
    """A reading whose rows are the page's blocks (`read --blocks`; readings made before 2026-11-14 say it as layout blocks-1)."""
    m = (rd or {}).get("method") or {}
    return bool(m.get("blocks")) or m.get("layout") == "blocks-1"


def _role(r) -> str:
    r = str(r or "").strip().lower().replace("_", "-")
    r = _ROLE_ALIAS.get(r, r)
    return r if r in ROLES else "other"


def page_box(b, region=None) -> list[float] | None:
    """A model's box_2d [ymin, xmin, ymax, xmax] (0-1000 of the image) as x0 y0 x1 y1 permille of the page (the image may be a region)."""
    try:
        y0, x0, y1, x1 = (float(v) for v in b)
    except (TypeError, ValueError):
        return None
    if not (0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000):
        return None
    if region:
        rx0, ry0, rx1, ry1 = region
        x0, x1 = rx0 + x0 / 1000 * (rx1 - rx0), rx0 + x1 / 1000 * (rx1 - rx0)
        y0, y1 = ry0 + y0 / 1000 * (ry1 - ry0), ry0 + y1 / 1000 * (ry1 - ry0)
    return [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]


_DISP = re.compile(r"\$\$(.+?)\$\$", re.S)
_ENV = re.compile(r"\\(?:begin|end)\{(?:aligned|align\*?|gather\*?|array|split|eqnarray\*?)\}(?:\{[^}]*\})?")


def _split_display(text: str) -> list[str]:
    """A display block that holds several printed lines (several $$…$$, or lines broken with \\\\ in an aligned environment) as one
    $$…$$ per line; a display written without dollars gets them."""
    t = text.strip()
    parts = _DISP.findall(t)
    if not parts:
        parts = [t.strip("$ ")]
    out = []
    for p in parts:
        p = _ENV.sub("", p)
        for line in re.split(r"\\\\(?:\[[^\]]*\])?", p):
            line = line.replace("&", "").strip()
            if line:
                out.append(f"$${line}$$")
    return out or [t]


_LEAD_HEAD = re.compile(r"^\s*(\*\*[^*]+?\*\*)\s*(?=\S)(.+)$", re.S)


def parse(got: dict, region=None) -> tuple[list[dict], list[dict]]:
    """The model's answer as (blocks [{role, marked, box}], figures [{number, caption, box, caption_box, shows, labels}]), with
    dig-a's own splits: one display per printed line, a bold heading at the head of a paragraph made a heading block of its own."""
    blocks = []
    flat = []

    def walk(items, path):
        for b in items or []:
            if not isinstance(b, dict):
                continue
            if isinstance(b.get("blocks"), list) and (str(b.get("role") or "").lower() == "group" or not str(b.get("text") or "").strip()):
                label = re.sub(r"\s+", " ", str(b.get("label") or b.get("text") or "group")).strip()[:80]
                walk(b["blocks"], path + [{"label": label, "box": page_box(b.get("box_2d") or b.get("box"), region)}])
            else:
                flat.append((b, path))
    walk(got.get("blocks"), [])
    for b, path in flat:
        text = str(b.get("text") or "").strip()
        if not text:
            continue
        role, box = _role(b.get("role")), page_box(b.get("box_2d") or b.get("box"), region)
        colno = path or None             # the groups this block is inside, outermost first, as read
        n_before = len(blocks)
        if role == "display" or (text.startswith("$$") and text.endswith("$$")):
            parts = _split_display(text)
            n = len(parts)
            for i, p in enumerate(parts):      # a block's box shared among its printed lines, top to bottom
                pb = box and [box[0], round(box[1] + (box[3] - box[1]) * i / n, 1), box[2], round(box[1] + (box[3] - box[1]) * (i + 1) / n, 1)]
                blocks.append({"role": "display", "marked": p, "box": pb, "split": n > 1 or None})
            for x in blocks[n_before:]:
                x["path"] = colno
            continue
        m = _LEAD_HEAD.match(text) if role in ("paragraph", "example") else None
        if m and len(markup.plain(m.group(1))) >= 4 and not re.fullmatch(r"\*\*\d+\.?\*\*", m.group(1)):
            blocks.append({"role": "heading", "marked": m.group(1), "box": box, "split": True})
            blocks.append({"role": role, "marked": m.group(2).strip(), "box": box, "split": True})
            for x in blocks[n_before:]:
                x["path"] = colno
            continue
        pics = [page_box(pc.get("box_2d") or pc.get("box"), region) for pc in (b.get("pictures") or []) if isinstance(pc, dict)]
        blocks.append({"role": role, "marked": text, "box": box, "path": colno, "said_part": str(b.get("part") or "").strip() or None, **({"pictures": pics} if pics else {})})
    figures = []
    for f in got.get("figures") or []:
        if not isinstance(f, dict):
            continue
        labels = []
        for lb in f.get("labels") or []:
            if isinstance(lb, dict) and str(lb.get("text") or "").strip():
                labels.append({"marked": str(lb["text"]).strip(), "box": page_box(lb.get("box_2d") or lb.get("box"), region)})
            elif isinstance(lb, str) and lb.strip():
                labels.append({"marked": lb.strip(), "box": None})
        num = str(f.get("number") or "").strip() or None
        if num:
            num = re.sub(r"^(fig(ure)?\.?\s*)", "", num, flags=re.I).strip(". ") or None
        figures.append({"number": num, "caption": str(f.get("caption") or "").strip() or None,
                        "box": page_box(f.get("box_2d") or f.get("box"), region),
                        "caption_box": page_box(f.get("caption_box_2d") or f.get("caption_box"), region),
                        "shows": str(f.get("shows") or "").strip() or None, "labels": labels})
    return blocks, figures


def _row(i: int, prefix: str, marked: str, role: str, box) -> dict:
    plain = markup.plain(marked)
    r = {"id": f"{prefix}{i:03d}", "cells": {"text": plain}, "role": role}
    if plain != marked:
        r["marked"] = {"text": marked}
    if box:
        r["box"] = box
    return r


def figure_name(fig: dict, k: int, taken: set) -> str:
    base = f"fig{lib.slugify(fig['number'], 'x', 12).replace('-', '')}" if fig.get("number") else f"figure{k}"
    name, n = base, 2
    while name in taken:
        name, n = f"{base}_{n}", n + 1
    taken.add(name)
    return name


def snap_figure(slug: str, page: int, box):
    """A figure's box snapped to the page's layout picture region it overlaps most (when `dig-a layout` stored one): (box, how)."""
    if not box:
        return None, None
    from . import words
    best, iou = None, 0.0
    for r in words.regions(slug, page):
        if str(r.get("label")) not in ("image", "figure", "chart", "picture"):
            continue
        v = words._iou(box, r["box"])
        if v > iou:
            best, iou = r, v
    if best and iou >= 0.4:
        return [round(v, 1) for v in best["box"]], "layout"
    return box, "reading"


def lines_named(el, st: dict) -> bool:
    """Whether a build reading names this part's lines to the model (`read`): a part of a few lines that reads as text (a page's
    headings, its notes), which may be printed in several places. A table of figures, or a long part, is named whole: the model is
    never shown its lines, so a run of them it gives is a guess."""
    from .pin import text_like
    return (st.get("kind") == "text" or (st.get("kind") == "table" and text_like(el, st))) and 1 < len(st["rows"]) <= 14


def _join_place(kept: dict, b: dict) -> None:
    """A part named again by a later block of the reading stands once, where it first stands: in the groups both stand in (a table
    read as its column heads in one group and its body in another is the table, in neither), over both their places."""
    p, q = kept.get("path") or [], b.get("path") or []
    n = 0
    while n < min(len(p), len(q)) and p[n].get("label") == q[n].get("label"):
        n += 1
    kept["path"] = p[:n] or None
    if kept.get("box") and b.get("box"):
        kept["box"] = _hull([kept["box"], b["box"]])


_LOCAL_FOOTNOTE_RX = re.compile(
    r"^(?:\(\d+\)\s|\*+\s|\d+\)\s|(?:notas?|notes?|fuentes?|sources?)(?:\b|[:.\-—]))",
    re.I,
)
_LOCAL_HEADING_CAPS_RX = re.compile(
    r"^(?:CUADRO|TABLEAU|TABLA|TABLE|CAP[IÍ]TULO|SECCI[ÓO]N|PART|CHAPTER)\b"
)
_LOCAL_HEADING_NUM_RX = re.compile(
    r"^(?:cuadro|tableau|tabla|table|cap[ií]tulo|secci[óo]n|part|chapter)\s+(?:n[°ºo.]?\s*)?(?:\d+|[IVXLCDM]+)\b",
    re.I,
)


def _norm_box(b) -> list[float] | None:
    """Clamp and validate a permille [x0, y0, x1, y1] box."""
    if not b or len(b) != 4:
        return None
    try:
        x0, y0, x1, y1 = (max(0.0, min(1000.0, float(v))) for v in b)
    except (TypeError, ValueError):
        return None
    if not (x0 < x1 and y0 < y1):
        return None
    return [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]


def _is_whole_page_box(b: list[float]) -> bool:
    return b[0] <= 10.0 and b[1] <= 10.0 and b[2] >= 990.0 and b[3] >= 990.0


def _part_page_box(el: Element, ost: dict) -> list[float] | None:
    """Page bounding box [x0, y0, x1, y1] for a recorded element from pin sidecar, figure box, region, or reading boxes."""
    from . import pin
    try:
        side = pin.load(el, ost)
    except Exception:          # noqa: BLE001
        side = None
    if side and not side.get("stale"):
        h = pin.hull(side)
        hdr = [hd["box"] for hd in side.get("header") or [] if hd.get("box") and hd.get("how") in pin.BOXED]
        if h and hdr:
            h = _hull([h, *hdr])
        elif not h:
            bs = [c["box"] for c in side.get("cells") or [] if c.get("box") and c.get("how") in pin.BOXED] + hdr
            h = _hull(bs)
        nb = _norm_box(h)
        if nb:
            return nb
    fig_box = _norm_box((ost.get("figure") or {}).get("box"))
    if fig_box:
        return fig_box
    try:
        reg = _norm_box(el.region(ost)[0])
    except Exception:          # noqa: BLE001
        reg = None
    if reg and not _is_whole_page_box(reg):
        return reg
    if ost.get("base"):
        try:
            rd = el.reading(ost["base"])
            bs = []
            for r in rd.get("rows") or []:
                if r.get("box"):
                    bs.append(r["box"])
                for cb in (r.get("cell_boxes") or {}).values():
                    if cb:
                        bs.append(cb)
            nb = _norm_box(_hull(bs))
            if nb:
                return nb
        except Exception:          # noqa: BLE001
            pass
    return reg


def _line_in_table(line_box: list[float], table_boxes: list[list[float]]) -> bool:
    """Whether a text line's center or at least 55% of its height overlaps a recorded table box."""
    lx0, ly0, lx1, ly1 = line_box
    lw, lh = lx1 - lx0, ly1 - ly0
    if lw <= 0 or lh <= 0:
        return False
    cx, cy = (lx0 + lx1) / 2.0, (ly0 + ly1) / 2.0
    for px0, py0, px1, py1 in table_boxes:
        if px0 - 2.0 <= cx <= px1 + 2.0 and py0 - 2.0 <= cy <= py1 + 2.0:
            return True
        y_ov = max(0.0, min(ly1, py1) - max(ly0, py0))
        x_ov = max(0.0, min(lx1, px1) - max(lx0, px0))
        if y_ov >= 0.55 * lh and x_ov >= 0.35 * lw:
            return True
    return False


def _classify_local_line(text: str, line_box: list[float] | None) -> str:
    """Assign a block role to one grounded text line returned by the local VLM reader."""
    if line_box is not None and line_box[3] <= 95.0:
        return "running-head"
    if _LOCAL_FOOTNOTE_RX.match(text):
        return "footnote"
    if len(text) <= 120:
        n_upper = sum(1 for ch in text if ch.isupper())
        n_lower = sum(1 for ch in text if ch.islower())
        if (n_upper >= 3 and n_lower <= 1) or _LOCAL_HEADING_CAPS_RX.match(text) or _LOCAL_HEADING_NUM_RX.match(text):
            return "heading"
    return "paragraph"


def _remap_box2d(b, crop: list[float]) -> list[float] | None:
    """Map crop-relative box_2d [ymin, xmin, ymax, xmax] into full-page permille box_2d."""
    try:
        y0, x0, y1, x1 = (float(v) for v in b)
    except (TypeError, ValueError):
        return None
    if not (0.0 <= x0 < x1 <= 1000.0 and 0.0 <= y0 < y1 <= 1000.0):
        return None
    rx0, ry0, rx1, ry1 = crop
    rw, rh = rx1 - rx0, ry1 - ry0
    return [
        round(ry0 + y0 / 1000.0 * rh, 1),
        round(rx0 + x0 / 1000.0 * rw, 1),
        round(ry0 + y1 / 1000.0 * rh, 1),
        round(rx0 + x1 / 1000.0 * rw, 1),
    ]


def _remap_got_boxes(got: dict, crop: list[float]) -> dict:
    """Remap all box_2d coordinates in a blocks/figures dict from crop permille to full-page permille."""
    def _walk_items(items):
        out = []
        for item in items or []:
            if not isinstance(item, dict):
                continue
            node = dict(item)
            if node.get("box_2d") is not None:
                mapped = _remap_box2d(node["box_2d"], crop)
                if mapped is not None:
                    node["box_2d"] = mapped
            if isinstance(node.get("blocks"), list):
                node["blocks"] = _walk_items(node["blocks"])
            if isinstance(node.get("pictures"), list):
                pics = []
                for pc in node["pictures"]:
                    if isinstance(pc, dict):
                        p = dict(pc)
                        if p.get("box_2d") is not None:
                            mp = _remap_box2d(p["box_2d"], crop)
                            if mp is not None:
                                p["box_2d"] = mp
                        pics.append(p)
                node["pictures"] = pics
            out.append(node)
        return out

    figs = []
    for fig in got.get("figures") or []:
        if not isinstance(fig, dict):
            continue
        f = dict(fig)
        if f.get("box_2d") is not None:
            mf = _remap_box2d(f["box_2d"], crop)
            if mf is not None:
                f["box_2d"] = mf
        if f.get("caption_box_2d") is not None:
            mc = _remap_box2d(f["caption_box_2d"], crop)
            if mc is not None:
                f["caption_box_2d"] = mc
        if isinstance(f.get("labels"), list):
            lbls = []
            for lb in f["labels"]:
                if isinstance(lb, dict):
                    item = dict(lb)
                    if item.get("box_2d") is not None:
                        ml = _remap_box2d(item["box_2d"], crop)
                        if ml is not None:
                            item["box_2d"] = ml
                    lbls.append(item)
                else:
                    lbls.append(lb)
            f["labels"] = lbls
        figs.append(f)

    return {
        "blocks": _walk_items(got.get("blocks") or []),
        "figures": figs,
        "notes": got.get("notes") or "",
    }


def _parse_blocks_json_fallback(raw: str) -> dict | None:
    """Parse a JSON blocks/figures payload from raw model text, returning None when invalid or empty."""
    txt = str(raw or "").strip()
    if not txt:
        return None
    if txt.startswith("```"):
        lines = txt.splitlines()
        if len(lines) >= 2:
            body = lines[1:-1] if lines[-1].strip().startswith("```") else lines[1:]
            txt = "\n".join(body).strip()
    start = txt.find("{")
    end = txt.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(txt[start : end + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    if not isinstance(obj.get("blocks"), list) and not isinstance(obj.get("figures"), list):
        return None
    parsed_blocks, parsed_figs = parse(obj, None)
    if not parsed_blocks and not parsed_figs:
        return None
    return {
        "blocks": obj.get("blocks") if isinstance(obj.get("blocks"), list) else [],
        "figures": obj.get("figures") if isinstance(obj.get("figures"), list) else [],
        "notes": str(obj.get("notes") or ""),
    }


def _try_read_blocks_dsl(
    vlm_reader_name: str,
    slug: str,
    page: int,
    box,
    hint: str | None,
) -> tuple[dict, dict] | None:
    """Query the local llama-server with the blocks DSL prompt, accepting DSL or JSON output."""
    dsl_env = os.environ.get("DIGA_VLM_BLOCKS_DSL", "").strip().lower()
    if dsl_env in ("0", "false", "off", "no"):
        return None

    from .models import diga_bridge, vlm_reader

    try:
        base_url, media_marker = diga_bridge.llama_server_props()
    except Exception:          # noqa: BLE001
        return None

    try:
        img = diga_bridge.render_page_rgb(slug, page, dpi=200, box=box)
        vlm = vlm_reader.DigaVLM.from_server(base_url, media_marker)
        res = vlm.read_blocks(img, hint=hint)
    except Exception:          # noqa: BLE001
        return None

    crop = _norm_box(box)
    has_dsl = any(str(b.get("text") or "").strip() for b in (res.get("blocks") or [])) or bool(res.get("figures"))
    if has_dsl:
        got = res.get("got") or {"blocks": [], "figures": [], "notes": res.get("notes") or ""}
        if crop is not None:
            got = _remap_got_boxes(got, crop)
        method = {
            "reader": vlm_reader_name,
            "family": "diga-vlm",
            "model": f"{vlm_reader_name}-v3",
            "dpi": 200,
            "box": box,
            "blocks_dsl": True,
        }
        if hint is not None:
            method["hint"] = hint
        return got, method

    json_got = _parse_blocks_json_fallback(res.get("raw_text") or "")
    if json_got is not None:
        if crop is not None:
            json_got = _remap_got_boxes(json_got, crop)
        method = {
            "reader": vlm_reader_name,
            "family": "diga-vlm",
            "model": f"{vlm_reader_name}-v1",
            "dpi": 200,
            "box": box,
            "blocks_dsl": False,
        }
        if hint is not None:
            method["hint"] = hint
        return json_got, method

    return None


def _read_blocks_local(
    reader: str,
    slug: str,
    page: int,
    box,
    hint: str | None,
    own: str | None,
    known_parts: list[tuple[str, dict]],
) -> tuple[dict, dict]:
    """Read a page as blocks using the local VLM blocks DSL path or text-reader fallback."""
    from .models import diga_bridge

    vlm_reader = "diga-vlm:4bit" if ":4bit" in reader else "diga-vlm"
    dsl_out = _try_read_blocks_dsl(vlm_reader, slug, page, box, hint)
    if dsl_out is not None:
        return dsl_out

    _cols, rows, method, notes = diga_bridge.read_element(vlm_reader, slug, page, "text", box=box, hint=hint)

    crop = _norm_box(box)
    table_boxes: list[list[float]] = []
    boxed_entries: list[tuple[float, float, int, dict]] = []
    unboxed_entries: list[dict] = []
    seq = 0

    for elem_id, info in known_parts:
        if not elem_id or elem_id == own:
            continue
        meta = info if isinstance(info, dict) else {}
        el = Element(lib.Ref(slug, page, elem_id))
        ost = meta if "base" in meta else (el.state() if el.exists() else meta)
        kind = str(meta.get("kind") or ost.get("kind") or "table")
        raw_nm = meta.get("name") if "name" in meta else ost.get("name")
        nm = raw_nm.get("text") if isinstance(raw_nm, dict) else raw_nm
        title_or_id = markup.plain(str(nm).strip()) if nm and str(nm).strip() else elem_id

        pbox = _norm_box(meta.get("box")) if meta.get("box") else (_part_page_box(el, ost) if el.exists() else None)
        if pbox is not None and crop is not None and _overlap(pbox, crop) <= 0.0:
            continue
        role = "table" if kind == "table" else kind
        if pbox is not None:
            if kind == "table" and not _is_whole_page_box(pbox):
                table_boxes.append(pbox)
            box_2d = [pbox[1], pbox[0], pbox[3], pbox[2]]
            blk = {"role": role, "text": title_or_id, "part": elem_id, "box_2d": box_2d}
            boxed_entries.append((box_2d[0], box_2d[1], seq, blk))
            seq += 1
        else:
            unboxed_entries.append({"role": role, "text": title_or_id, "part": elem_id})

    for r in rows or []:
        t = str((r.get("cells") or {}).get("text") or "").strip()
        if not t:
            continue
        b = _norm_box(r.get("box"))
        if b is not None and table_boxes and _line_in_table(b, table_boxes):
            continue
        role = _classify_local_line(t, b)
        if b is not None:
            box_2d = [b[1], b[0], b[3], b[2]]
            blk = {"role": role, "text": t, "box_2d": box_2d}
            boxed_entries.append((box_2d[0], box_2d[1], seq, blk))
            seq += 1
        else:
            unboxed_entries.append({"role": role, "text": t})

    boxed_entries.sort(key=lambda item: (item[0], item[1], item[2]))
    out_blocks = [item[3] for item in boxed_entries] + unboxed_entries

    out_method = dict(method or {})
    out_method["reader"] = out_method.get("reader") or vlm_reader
    out_method["family"] = out_method.get("family") or "diga-vlm"
    out_method["model"] = out_method.get("model") or f"{vlm_reader}-v1"
    if hint is not None:
        out_method.setdefault("hint", hint)
    got = {"blocks": out_blocks, "figures": [], "notes": notes or ""}
    return got, out_method


def read(reader: str, slug: str, page: int, box=None, hint: str | None = None, own: str | None = None,
         expected_parts: list[str] | None = None) -> dict:
    """Ask the model; returns {"text": (cols, rows, method, notes), "figures": [(fig, cols, rows)], "raw": answer}.
    The reading says how the page is built over what the page already holds: every part recorded on the page (a table, a figure, a
    page heading, its notes: whatever it is and whatever it is called) is named to the model, which says which block is which. `own`:
    the element this reading is for (not one of the parts)."""
    known = []
    known_parts: list[tuple[str, dict]] = []
    rows_of: dict = {}
    shown: dict = {}                 # the lines of each part the model is told of: listed below, or named in the agent's hint
    told = hint_rows(hint)
    try:
        from . import items as _I
        from .element import all_elements as _all
        for o in _all(slug, pages={page}):
            ost = o.state()
            if o.ref.element != own and not ost.get("retired") and ost.get("base") and not _I.rough_layer(o, ost) \
                    and not (ost.get("kind") == "text" and is_blocks_reading(o.reading(ost["base"]))):
                try:
                    nm = (ost.get("name") or {}).get("text") if isinstance(ost.get("name"), dict) else ost.get("name")
                except Exception:          # noqa: BLE001
                    nm = None
                heads = ", ".join(str(c.get("name") or c["id"]) for c in (ost.get("columns") or [])[:5]) if ost.get("kind") == "table" else ""
                first = next((str(v) for cells in ost["rows"].values() for v in cells.values() if str(v or "").strip()), "")
                line = f'{o.ref.element}: {nm or ost["kind"]}' + (f" (columns: {heads})" if heads else "") + (f' (begins: "{first[:50]}")' if first else "")
                # a part of a few lines (a page's headings, its notes) may be printed in several places: its lines are named too
                if told & set(ost["rows"]):
                    shown[o.ref.element] = [r for r in ost["rows"] if r in told]
                if lines_named(o, ost):
                    line += "".join(f'\n    {o.ref.element}/{rid}: "' + " ".join(str(v) for v in cells.values() if str(v or "").strip())[:60] + '"'
                                    for rid, cells in ost["rows"].items())
                    rows_of[o.ref.element] = shown[o.ref.element] = list(ost["rows"])
                known.append((o.ref.element, line))
                known_parts.append((o.ref.element, ost))
    except Exception:          # noqa: BLE001
        known = []
        known_parts = []
    known_ids = {k[0] for k in known}
    extra_eps = list(expected_parts or ())
    if not extra_eps and os.environ.get("DIGA_EXPECTED_PARTS"):
        extra_eps = [x.strip() for x in os.environ["DIGA_EXPECTED_PARTS"].split(",") if x.strip()]
    for ep in extra_eps:
        if ep and ep != own and ep not in known_ids:
            known.append((ep, f"{ep}: table"))
            known_ids.add(ep)
    if readers.is_custom(reader):
        got, method = _read_blocks_local(reader, slug, page, box, hint, own, known_parts)
        blocks, figures = parse(got, None)
    else:
        ask = PROMPT + ("\nThe parts of this page already recorded, by id:\n" + "\n".join(k[1] for k in known) +
                        '\nA block that is one of them gets "part": its id, and its "text" may then be a few words only. Where a part\'s lines '
                        'are listed and the block is only some of them (the note under one table, when the notes part holds the notes of two), '
                        '"part" is those lines: "footnotes/r001", or a run "head/r002-r004". What none of them holds is given in full.' if known else "")
        got, method = readers.ask_page(reader, slug, page, ask, box, hint,
                                       retry_note=" A block that is one of the recorded parts gets a few words of text only." if known else None)
        blocks, figures = parse(got, box)
    ids = {k[0] for k in known}
    # The reading says how the page is built: its blocks in the order they are printed, a table among them where a table stands. A
    # table block is kept as a block of role `table` (the text does not hold the table's figures: the table element does) and, where
    # a table element of the page is placed there, it says which one (`part`). So the hierarchy (this column holds that table) is
    # what was read, not something worked out afterwards.
    try:
        from . import pin
        from .element import all_elements
        tabs = []
        for o in all_elements(slug, pages={page}):
            ost = o.state()
            if ost.get("kind") not in ("table", "figure") or ost.get("retired") or not ost.get("base") or (ost["kind"] == "table" and pin.text_like(o, ost)):
                continue
            side = pin.load(o, ost)
            h = (pin.hull(side) if side and not side.get("stale") else None) or (ost.get("figure") or {}).get("box") or o.reading(ost["base"]).get("box")
            if h:
                tabs.append((h, str(o.ref)))

        def table_at(b):
            if not b:
                return None
            x, y = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            return next((ref for t, ref in tabs if t[0] - 2 <= x <= t[2] + 2 and t[1] - 2 <= y <= t[3] + 2), None)
        kept, seen = [], set()
        at: dict = {}                   # what was kept for a part (or some lines of it): where it stands
        for b in blocks:
            sp = b.pop("said_part", None)
            sp, prows = part_spec(sp, rows_of)
            # lines of a part count only where the model was shown them, and only lines the part has: the lines of a table of figures
            # are never named to it, so a run it gives for one ('imp/r001-r056') is its guess at the count, not the record (R104)
            prows = [r for r in prows or () if r in shown.get(sp, ())] or None
            ref = f"{slug}/p{page}/{sp}" if sp in ids else table_at(b.get("box"))
            if sp in ids and (b["role"] != "table" or prows):
                key = (ref, tuple(prows or ()))
                if key in seen:
                    _join_place(at[key], b)     # a part (or the same lines of it) named by several blocks stands once, where it first stands
                    continue
                seen.add(key)
                kept.append({**b, "marked": PART, "part": ref, "said": b.get("marked"), **({"part_rows": prows} if prows else {})})
                at[key] = kept[-1]
            elif ref:
                if (ref, ()) in seen:
                    _join_place(at[(ref, ())], b)     # several blocks of one table (its column heads, its body): the table once
                    continue
                seen.add((ref, ()))
                kept.append({**b, "role": "table", "marked": PART, "part": ref, "said": b.get("marked")})
                at[(ref, ())] = kept[-1]
            elif b["role"] == "table":
                kept.append({**b, "part": None})          # a table no part holds: its text stays, as read (nothing else holds it)
            else:
                kept.append(b)
        blocks = kept
    except Exception:          # noqa: BLE001
        pass
    if not blocks and not figures:
        raise lib.DigaError("the model returned no blocks and no figures for this page: check the box, or read again")
    method.update(blocks=True, blocks_version=VERSION, prompt_version=readers.PROMPT_VERSION, lines_named=shown)
    cols = [{"id": "text", "name": "text"}]
    rows = [_row(i + 1, "b", b["marked"], b["role"], b["box"]) for i, b in enumerate(blocks)]
    for r, b in zip(rows, blocks):          # pictures printed among the block's text (▣), each with its box, in order
        if b.get("pictures"):
            r["pictures"] = {"text": [p for p in b["pictures"]]}
    for r, b in zip(rows, blocks):
        if b.get("split"):
            r["split"] = True
        if b.get("role") == "table":
            r["part"] = b.get("part")          # the element printed here (None: a table the page prints that no element holds yet)
        if b.get("part"):
            r["part"] = b["part"]              # a block that is a recorded part of the page (or some lines of it), whatever its role
            if b.get("part_rows"):
                r["part_rows"] = b["part_rows"]
        if b.get("path"):
            r["path"] = b["path"]              # the groups the block is inside (outermost first), as the reading gave them
    out_figs = []
    for f in figures:
        frows = []
        if f["caption"]:
            frows.append(_row(1, "r", f["caption"], "caption", f["caption_box"]))
        for lb in f["labels"]:
            frows.append(_row(len(frows) + 1, "r", lb["marked"], "label", lb["box"]))
        fbox, how = snap_figure(slug, page, f["box"])
        info = {"number": f["number"], "caption": markup.plain(f["caption"]) if f["caption"] else None,
                "caption_marked": f["caption"] if f["caption"] and markup.has_markup(f["caption"]) else None,
                "shows": f["shows"], "shows_src": "model" if f["shows"] else None, "box": fbox, "box_how": how,
                "box_model": f["box"]}
        out_figs.append((info, cols, frows))
    return {"text": (cols, rows, method, got.get("notes") or None), "figures": out_figs, "method": method}


def store(slug: str, page: int, name: str, got: dict, by: str, box=None, adopt: str | None = None) -> dict:
    """Keep a blocks reading: the text element `name` and one figure element per figure (a new reading on an element that exists,
    adopted when `adopt` gives the reason). Returns {"text": reading, "figures": [(element, reading, new)]}."""
    cols, rows, method, notes = got["text"]
    el = Element(lib.Ref(slug, page, name))
    existed = el.exists()
    rd = el.add_reading("text", cols, rows, method, by, box=box, notes=notes)
    if existed and adopt:
        el.adopt(rd["id"], adopt, by)
    figs = []
    k = 0
    used: set = set()
    for info, fcols, frows in got["figures"]:
        k += 1
        fname = figure_name(info, k, used)
        fel = Element(lib.Ref(slug, page, fname))
        new = not fel.exists()
        frd = fel.add_reading("figure", fcols, frows, {**method, "figure_of": str(el.ref)}, by, box=info["box"], extra={"figure": info})
        if not new and adopt:
            fel.adopt(frd["id"], adopt, by)
        if new and info.get("number"):
            fel._append("name", by, name=f"Fig. {info['number']}", src="printed")
        figs.append((fel, frd, new))
    return {"element": el, "text": rd, "figures": figs}


# ---- the viewer's `text` ------------------------------------------------------------------------------------------------

_TAG = re.compile(r"\\tag\*?\{([^}]*)\}")
_ART = re.compile(r"^\s*(?:Art(?:icle)?\.?\s*)?(\d{1,4})\s*\.\s+\S")
_REF_EQ = re.compile(r"\b(?:Eqs?|Equations?|Formulae?|Formulas?)\.?\s*\((\d{1,3}[a-z]?)\)")
_REF_PAR = re.compile(r"(?<![\w(])\((\d{1,3}[a-z]?)\)(?!\s*[=+\-])")
_REF_FIG = re.compile(r"\bFigs?\.?\s*(\d{1,4}[a-z]?)\b", re.I)
_REF_ART = re.compile(r"\bArts?\.?\s*(\d{1,4})\b")


def _disp_source(marked: str | None, plain: str) -> tuple[str, str | None]:
    """A display's LaTeX without its number, and the number: from `$$…\\tag{n}$$`, else from a printed '(n)' at the end."""
    src = None
    if marked:
        m = _DISP.search(marked)
        src = m.group(1) if m else None
    if src is None:
        src = plain
    t = _TAG.search(src)
    if t:
        return _TAG.sub("", src).strip(), t.group(1)
    m = re.search(r"\s\((\d{1,3}[a-z]?)\)\s*$", src)
    if m:
        return src[:m.start()].strip(), m.group(1)
    return src.strip(), None


def _structure(el: Element, st: dict, roles: dict) -> dict:
    """Groups of displayed lines (a run of display rows, broken by any other row), their numbers, and each row's article."""
    groups, equations, unstructured = [], [], []
    article, cur = None, None
    arts = {}
    marked = st.get("marked") or {}
    for rid, cells in st["rows"].items():
        role = roles.get(rid)
        plain = cells.get("text") or next((v for v in cells.values() if v), "") or ""
        if role == "heading":
            m = _ART.match(plain)
            if m:
                article = m.group(1)
        arts[rid] = article
        mk = marked.get((rid, "text"))
        if role == "display":
            latex, tag = _disp_source(mk, plain)
            if cur is None:
                cur = {"id": rid, "rows": [], "tags": [], "latex": []}
                groups.append(cur)
            cur["rows"].append(rid)
            cur["latex"].append(latex)
            if tag:
                cur["tags"].append({"tag": tag, "label": f"({tag})", "row": rid})
                equations.append({"row": rid, "tag": tag, "label": f"({tag})", "latex": latex, "group": f"{el.ref}/{cur['id']}", "article": article})
        else:
            cur = None
            if mk and _TAG.search(mk):          # a numbered formula in a row not read as a display
                for t in _TAG.findall(mk):
                    unstructured.append({"row": rid, "tag": t, "label": f"({t})"})
    return {"groups": groups, "equations": equations, "unstructured_equations": unstructured, "articles": arts}


_INDEX: dict = {}
_INDEX_VER = 1


def book_index(slug: str) -> dict:
    """Every equation number, figure and numbered article on the book's read pages: {"eq": [...], "fig": [...], "art": [...]}, cached
    against the event logs' signatures."""
    from . import viewer
    logs = viewer._logs(slug)
    sigs = [(str(p), viewer._sig(p)) for p in logs]
    sig = tuple(sigs)
    hit = _INDEX.get(slug)
    if hit and hit[0] == sig:
        return hit[1]
    cache_path = lib.cache_dir(slug) / "blocks_index.json"
    disk = None
    try:
        raw = lib.read_json(cache_path)
        if isinstance(raw, dict) and raw.get("v") == _INDEX_VER and isinstance(raw.get("logs"), dict):
            disk = raw["logs"]
    except Exception:          # noqa: BLE001
        disk = None
    stored = dict(disk) if disk is not None else {}
    cur_keys = {k for k, _ in sigs}
    dirty = disk is None or any(k not in cur_keys for k in stored)
    new_stored: dict = {}
    out = {"eq": [], "fig": [], "art": []}
    for log, (key, s) in zip(logs, sigs):
        s_list = list(s) if isinstance(s, tuple) else s
        prev = stored.get(key)
        if prev is not None and prev.get("sig") == s_list:
            entry = prev
        else:
            dirty = True
            eqs, figs, arts = [], [], []
            try:
                el = viewer._element(slug, log)
                st = el.state()
            except Exception:          # noqa: BLE001
                st = None
            if st and st.get("base") and not st.get("retired") and st["kind"] in ("text", "figure"):
                if st["kind"] == "figure":
                    f = st.get("figure") or {}
                    if f.get("number"):
                        figs.append({"key": str(f["number"]), "ref": str(el.ref), "page": el.ref.page, "box": f.get("box"),
                                     "label": f"Fig. {f['number']}, p{el.ref.page}"})
                else:
                    roles = {r: v.get("role") for r, v in st["roles"].items()}
                    sv = _structure(el, st, roles)
                    for e in sv["equations"]:
                        eqs.append({"key": e["tag"], "ref": str(el.ref), "row": e["row"], "page": el.ref.page, "article": e["article"],
                                    "group": e["group"], "label": f"equation ({e['tag']}), p{el.ref.page}"})
                    for rid, role in roles.items():
                        if role == "heading":
                            m = _ART.match(st["rows"][rid].get("text") or "")
                            if m:
                                arts.append({"key": m.group(1), "ref": str(el.ref), "row": rid, "page": el.ref.page,
                                             "label": f"Art. {m.group(1)}, p{el.ref.page}"})
            entry = {"sig": s_list, "eq": eqs, "fig": figs, "art": arts}
        new_stored[key] = entry
        out["eq"].extend(entry["eq"])
        out["fig"].extend(entry["fig"])
        out["art"].extend(entry["art"])
    if dirty:
        try:
            lib.write_json(cache_path, {"v": _INDEX_VER, "logs": new_stored})
        except Exception:          # noqa: BLE001
            pass
    _INDEX[slug] = (sig, out)
    return out


def _resolve(kind: str, key: str, el: Element, article, idx: dict) -> tuple[dict | None, str | None]:
    cands = [c for c in idx[{"equation": "eq", "figure": "fig", "article": "art"}[kind]] if c["key"] == key]
    if not cands:
        return None, f"no {kind} {key} on the pages read so far"
    page = el.ref.page
    if kind == "equation":
        same_art = [c for c in cands if article and c.get("article") == article and abs(c["page"] - page) <= 30]
        if same_art:
            c = min(same_art, key=lambda c: abs(c["page"] - page))
            return dict(c, how="same article" if c["page"] != page or c["ref"] == str(el.ref) else "same page"), None
        here = [c for c in cands if c["page"] == page]
        if here:
            return dict(here[0], how="same page"), None
        before = [c for c in cands if c["page"] < page]
        if before:          # an equation is cited after it is printed: the nearest one before
            c = max(before, key=lambda c: c["page"])
            return dict(c, how="nearest page before"), None
        return None, f"equation ({key}) is printed only after this page (p{cands[0]['page']}): not taken as the one meant"
    c = min(cands, key=lambda c: abs(c["page"] - page))
    return dict(c, how="same page" if c["page"] == page else f"p{c['page']}"), None


def references(el: Element, st: dict, roles: dict, articles: dict, boxes: dict) -> list[dict]:
    """Mentions in the running text of an equation ('Eq. (3)', '(4)' where (4) is an equation's number), a figure ('Fig. 41') or an
    article ('Art. 62'), each with its target {ref, row, page, label, how, box, group} or why it is unresolved."""
    from . import track          # the index of the whole book: what a kept result depends on is the index, not every element
    idx = track.value(book_index, el.ref.slug)
    known = {c["key"] for c in idx["eq"]}
    out = []
    for rid, cells in st["rows"].items():
        if roles.get(rid) in ("display", "running-head", "page-number"):
            continue
        text = cells.get("text") or ""
        found = []
        for m in _REF_EQ.finditer(text):
            found.append(("equation", m.group(1), m.group(0), m.start()))
        for m in _REF_PAR.finditer(text):
            if m.group(1) in known and not any(f[3] <= m.start() < f[3] + len(f[2]) for f in found):
                found.append(("equation", m.group(1), m.group(0), m.start()))
        for m in _REF_FIG.finditer(text):
            found.append(("figure", m.group(1), m.group(0), m.start()))
        for m in _REF_ART.finditer(text):
            found.append(("article", m.group(1), m.group(0), m.start()))
        for kind, key, said, _at in sorted(found, key=lambda f: f[3]):
            tgt, why = _resolve(kind, key, el, articles.get(rid), idx)
            if tgt:
                tgt = {k: tgt.get(k) for k in ("ref", "row", "page", "label", "how", "box", "group") if tgt.get(k) is not None or k == "row"}
                if tgt.get("row") and tgt["ref"] == str(el.ref) and not tgt.get("box"):
                    tgt["box"] = boxes.get(tgt["row"])
                if tgt.get("ref") != str(el.ref) and tgt.get("row") and not tgt.get("box"):
                    tgt["box"] = _row_box(tgt["ref"], tgt["row"])
            out.append({"row": rid, "kind": kind, "key": key, "text": said, "target": tgt, "unresolved": why})
    return out


def _row_box(ref: str, row: str):
    try:
        el = Element(lib.Ref.parse(ref))
        from . import lines
        v = lines.view(el, el.state())
        b = (v["blocks"].get(row) or {}).get("box")
        return b or el.state()["boxes"].get(row)
    except Exception:          # noqa: BLE001
        return None


def text_view(el: Element, st: dict, placed: dict | None = None) -> dict:
    """The element's `text` for the viewer: {blocks, roles, groups, equations, unstructured_equations, references, figure}.
    `placed`: the lines view (lines.view), whose block boxes are preferred to the reading's."""
    roles = {r: v.get("role") for r, v in st.get("roles", {}).items() if v.get("role")}
    base = el.reading(st["base"]) if st.get("base") else {}
    is_blocks = is_blocks_reading(base)
    pblocks = (placed or {}).get("blocks") or {}
    boxes = {r: (pblocks.get(r) or {}).get("box") or st["boxes"].get(r) for r in st["rows"]}
    out = {"blocks": is_blocks and st["kind"] == "text", "roles": roles, "groups": [], "equations": [], "references": [], "figure": None,
           "unstructured_equations": []}
    if st["kind"] == "figure":
        out["figure"] = figure_view(el, st, boxes)
        return out
    if not roles and not any(_TAG.search(m or "") for m in (st.get("marked") or {}).values()):
        out["references"] = references(el, st, roles, {}, boxes) if is_blocks else []
        return out
    s = _structure(el, st, roles)
    for e in s["equations"]:
        e["box"] = boxes.get(e["row"])
    out.update(groups=s["groups"], equations=s["equations"], unstructured_equations=s["unstructured_equations"],
               references=references(el, st, roles, s["articles"], boxes))
    return out


def figure_view(el: Element, st: dict, boxes: dict) -> dict:
    f = dict(st.get("figure") or {})
    roles = {r: v.get("role") for r, v in st.get("roles", {}).items()}
    marked = st.get("marked") or {}
    cap_row = next((r for r in st["rows"] if roles.get(r) == "caption"), None)
    labels = []
    for rid, cells in st["rows"].items():
        if roles.get(rid) == "caption":
            continue
        item = {"row": rid, "text": cells.get("text") or "", "box": boxes.get(rid)}
        if marked.get((rid, "text")):
            item["marked"] = marked[(rid, "text")]
        labels.append(item)
    return {"number": f.get("number"), "caption": (st["rows"][cap_row].get("text") if cap_row else f.get("caption")),
            "caption_marked": marked.get((cap_row, "text")) if cap_row else f.get("caption_marked"), "caption_row": cap_row,
            "caption_box": boxes.get(cap_row) if cap_row else None, "shows": f.get("shows"), "shows_src": f.get("shows_src"),
            "shows_by": f.get("shows_by"), "box": f.get("box"), "box_how": f.get("box_how"), "labels": labels}


def part_spec(sp, rows_of: dict | None = None) -> tuple[str | None, list[str] | None]:
    """'footnotes' -> ('footnotes', None); 'footnotes/r001' -> ('footnotes', ['r001']); 'head/r002-r004' -> the run (in the part's own
    order when its rows are known)."""
    sp = str(sp or "").strip()
    if not sp:
        return None, None
    name, _, rows = sp.partition("/")
    if not rows:
        return name, None
    out = []
    for piece in re.split(r"\s*,\s*", rows):
        a_, _, b_ = piece.partition("-")
        known = (rows_of or {}).get(name)
        if b_ and known and a_ in known and b_ in known:
            out += known[known.index(a_):known.index(b_) + 1]
        elif b_ and re.fullmatch(r"[a-z]+\d+", a_) and re.fullmatch(r"[a-z]+\d+", b_):
            pre, w = re.match(r"[a-z]+", a_).group(0), len(a_) - len(re.match(r"[a-z]+", a_).group(0))
            out += [f"{pre}{k:0{w}d}" for k in range(int(a_[len(pre):]), int(b_[len(pre):]) + 1)]
        else:
            out.append(piece)
    return name, out or None


def make_tables(el, reader: str, by: str, say=print) -> list[str]:
    """What the page's reading sees as a table is a table. Each table block of the text's reading that no part of the page holds is
    read as a table (the ordinary table reading, on the place the reading gave) and becomes a part of the page of its own, named like
    the page's other tables; the block then says it is that part. The same as figures, which the reading already makes parts of.
    Returns the refs made. A block with no place cannot be read apart: it keeps its rows as text and is left to the agent."""
    import re as _re
    from . import readers
    from .element import Element, all_elements
    st = el.state()
    rd = el.reading(st["base"])
    if not is_blocks_reading(rd):
        return []
    said = st.get("struct") or {}
    made = []
    for r in rd.get("rows") or []:
        if r.get("role") != "table" or r.get("part") or (said.get(r["id"]) or {}).get("part"):
            continue
        box = r.get("box")
        if not box:
            say(f"  {el.ref}/{r['id']}: a table the page prints, with no place given: not made a part; its rows stay in the text")
            continue
        used = {o.ref.element for o in all_elements(el.ref.slug, pages={el.ref.page}, retired=True)}
        n = max([int(m.group(1)) for u in used for m in [_re.fullmatch(r"t(\d+)", u)] if m] or [0]) + 1
        name = f"t{n:02d}"
        pad = [max(0.0, box[0] - 6), max(0.0, box[1] - 4), min(1000.0, box[2] + 6), min(1000.0, box[3] + 4)]
        try:
            cols, rows, method, notes = readers.read(reader, el.ref.slug, el.ref.page, "table", pad, None)
        except Exception as e:          # noqa: BLE001  (the reading failed: the rows stay in the text, the agent is told)
            say(f"  {el.ref}/{r['id']}: a table the page prints could not be read apart ({e}); its rows stay in the text")
            continue
        t = Element(lib.Ref(el.ref.slug, el.ref.page, name))
        method = {**method, "from_block": f"{el.ref}/{r['id']}"}
        t.add_reading("table", cols, rows, method, by, box=pad, notes=notes)
        el.set_block(r["id"], by, "the table the page's reading saw here, read as a table", part=str(t.ref))
        made.append(str(t.ref))
        say(f"  {t.ref}: the table the page prints at {el.ref.element}/{r['id']} read as a table of its own, {len(rows)} rows x {len(cols)} columns "
            f"(to check like any table: dig-a show {t.ref}; name it: dig-a name)")
    return made


# ---- where a block is printed, from what the page's parts already hold (R78) ----------------------------------------------------

def _hull(bs):
    bs = [b for b in bs or [] if b]
    return [round(min(b[0] for b in bs), 1), round(min(b[1] for b in bs), 1), round(max(b[2] for b in bs), 1),
            round(max(b[3] for b in bs), 1)] if bs else None


def _area(b) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _overlap(a, b) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def part_boxes(ref: str, rows=None) -> list[list[float]] | None:
    """Where a part of the page is printed, from its own record: a text's printed lines as placed (or boxed by hand), a table's cells
    as pinned (or boxed by hand), a figure's box; only the rows named when `rows`. A table gives one box (the hull of its cells: a table
    is one place); a text gives its lines (a text can stand in several places, around other parts). None when the part has no place
    known (not pinned, pinned before it changed, no words)."""
    from . import pin, witness
    try:
        el = Element(lib.Ref.parse(ref))
        if not el.exists():
            return None
        st = el.state()
    except Exception:          # noqa: BLE001
        return None
    if st.get("retired") or not st.get("base"):
        return None
    rows = set(rows or [])
    if st["kind"] == "figure":
        b = (st.get("figure") or {}).get("box")
        return [b] if b else None
    if st["kind"] == "text" or (st["kind"] == "table" and pin.text_like(el, st)):
        bs = [b for u in witness._units(el, st) if not rows or u["row"] in rows for b in u["boxes"] if b]
        return bs or None
    side = pin.load(el, st)
    if not side or side.get("stale"):
        return None
    if rows:
        h = _hull([c["box"] for c in side["cells"] if c["row"] in rows and c.get("box") and c.get("how") in pin.BOXED])
    else:
        h = pin.hull(side)
    return [h] if h else None


def _share_in(A, B) -> float:
    """How much of the print A stands on (its boxes' area) B stands on too."""
    tot = sum(_area(a) for a in A)
    return sum(min(_area(a), sum(_overlap(a, b) for b in B)) for a in A) / tot if tot else 0.0


SAME_PRINT = 0.5      # two blocks share more than this of the smaller one's print: they claim one printing


def place_faults(el, st: dict, bl: list[dict] | None = None) -> list[dict]:
    """Pairs of blocks of a page's build that stand on the same print: [{a, b, a_part, b_part, share, a_box, b_box}]. A block that is
    a recorded part stands where that part's own cells or lines are; a block that is no part, where the reading or the line placer put
    it. Two blocks of one part (the notes of a table printed several to a line) are not compared. A fact, not a fault decided: one of
    the two is usually placed on the other's print (a table's head traced onto the table above, a line boxed across both columns), but
    a title can be printed inside another part's rules. A heading run in on its paragraph's first printed line (Crockett pdf 69
    '62. Sine and Cosine … Angles.' / '— Let x and y …'; pdf 188 '178. Legendre's Theorem.' / '—If the sides …') shares that line
    side by side, not the same print: the next block, beginning on the heading's last line just after it ends, the two sharing no
    print line by line, is not listed. A block that is no part is also held line by line against the parts: one of its placed lines
    standing on a part's print (`_reaches`) makes the pair a fact (`line`), whatever the hulls share."""
    from . import paras
    bl = paras.blocks(el, st) if bl is None else bl
    own_lines: dict = {}
    if el is not None:
        try:            # where a block that is no part has its printed lines (for a heading run in on its paragraph)
            from . import lines as _L
            own_lines = _L.view(el, st).get("lines") or {}
        except Exception:          # noqa: BLE001
            own_lines = {}
    def lines_of(b):
        return [L["box"] for r in b["rows"] for L in own_lines.get(r) or [] if L.get("box")] if not b.get("part") else []

    def run_in(a, b):
        """b follows a in reading order and begins on a's last printed line where a ends (the two lines' words may touch: a few
        permille of overlap), and line by line they do not stand on one print: a heading run in on its paragraph's first line."""
        la, lb = lines_of(a), lines_of(b)
        if not la or not lb or max(_share_in(la, lb), _share_in(lb, la)) > SAME_PRINT:
            return False
        x, y = la[-1], lb[0]
        same_line = min(x[3], y[3]) - max(x[1], y[1]) > 0.5 * min(x[3] - x[1], y[3] - y[1])
        return same_line and x[2] - 30 <= y[0] <= x[2] + 30 and y[2] > x[2]
    order = {id(b): i for i, b in enumerate(bl)}
    placed = []
    for b in bl:
        bs = b.get("boxes") or ([b["box"]] if b.get("box") else None)
        if bs:
            placed.append((b, bs))
    out = []
    for i, (a, A) in enumerate(placed):
        for b, B in placed[i + 1:]:
            if a.get("part") and a.get("part") == b.get("part"):
                continue
            if A == B:                  # one block the reading's split made two (a heading run into its paragraph): one place
                continue
            if order[id(b)] == order[id(a)] + 1 and run_in(a, b):
                continue
            share = max(_share_in(A, B), _share_in(B, A))
            line = None
            if share <= SAME_PRINT:         # a printed line of a block that is no part, placed on a part's print (line by line)
                for x_, y_, P in ((a, b, B), (b, a, A)):
                    if x_.get("part") or not y_.get("part"):
                        continue
                    line = next((L for L in lines_of(x_) if _reaches(L, P)), None)
                    if line:
                        break
            if share > SAME_PRINT or line:
                out.append({"a": a["rows"][0], "b": b["rows"][0], "a_part": a.get("part"), "b_part": b.get("part"), "share": round(share, 2),
                            "a_box": _hull(A), "b_box": _hull(B), **({"line": [round(v, 1) for v in line]} if line else {})})
    return out


def _reaches(L, P) -> bool:
    """A placed line stands on a part's print: most of the line inside the part's place, or the line running into it on the same
    printed line (over half its height, a tenth of its width or more). Mulhall 1899 pdf 744: 'Debt amounts to 8 millions …' placed
    from x 361, inside t01 (the left column); 'Public debt …' with a first line of t06's words."""
    w, h = L[2] - L[0], L[3] - L[1]
    if w <= 0 or h <= 0:
        return False
    for p in P:
        xo = max(0.0, min(L[2], p[2]) - max(L[0], p[0]))
        yo = max(0.0, min(L[3], p[3]) - max(L[1], p[1]))
        if xo * yo > 0.5 * w * h or (yo > 0.5 * h and xo > 0.1 * w):
            return True
    return False
