"""Compact, spatially grounded, lossless faithful format (GFT) for DigaVLM.

Format for tables::

    COLS: label[45-290] | c01[295-362] | c02[363-429]
    HEAD: PAYS | 1934 | 1935
    R 180-198 {section} | ASIE. | |
    R 200-214 | Birmanie | 9 | 13
    R 215-229 | Indes 1) | 2) 1 204 | -
    R 230-245 {total} | Total | 1 213 | 13
    NOTES: 1) Sans les États princiers.

Format for running text / footnotes / heads::

    L 091-103 | The production of meat at the same weight of carcase
    L 106-115 | as in Spain was:—

All coordinates are integer permille [0..1000] relative to the input image.
"""
from __future__ import annotations

from collections import Counter
import re
from typing import Any

VALID_ROLES = frozenset(
    {"section", "item", "data", "subtotal", "total", "carried", "mean", "note", "units", "head"}
)

_COLS_HDR_RE = re.compile(r"^COLS\s*:(.*)$")
_HEAD_HDR_RE = re.compile(r"^HEAD\s*:(.*)$")
_NOTES_HDR_RE = re.compile(r"^NOTES\s*:(.*)$")
_COL_RE = re.compile(r"^(.*?)\s*\[\s*(\d{1,4}(?:\.\d+)?)\s*[-–—,]\s*(\d{1,4}(?:\.\d+)?)\s*\]\s*$")
_EMPTY_BRACKETS_RE = re.compile(r"^(.*?)\s*\[\s*\]\s*$")
_ROW_PREFIX_RE = re.compile(
    r"^R(?:\s*(\d{1,4}(?:\.\d+)?)\s*[-–—]\s*(\d{1,4}(?:\.\d+)?))?(?:\s*\{([A-Za-z_]+)\})?\s*$"
)
_LINE_PREFIX_RE = re.compile(
    r"^L(?:\s*(\d{1,4}(?:\.\d+)?)\s*[-–—]\s*(\d{1,4}(?:\.\d+)?))?\s*$"
)


def _esc(s: str) -> str:
    s = "" if s is None else str(s)
    return s.replace("\\", "\\\\").replace("|", "\\|").replace("\n", "\\n").replace("\r", "")


def _unesc(s: str) -> str:
    out: list[str] = []
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n:
            nxt = s[i + 1]
            if nxt == "|":
                out.append("|")
            elif nxt == "n":
                out.append("\n")
            elif nxt == "\\":
                out.append("\\")
            else:
                out.append(ch)
                out.append(nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _split_pipes(line: str) -> list[str]:
    """Split a line on unescaped '|' characters, preserving empty cells."""
    parts: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n:
            buf.append(ch)
            buf.append(line[i + 1])
            i += 2
        elif ch == "|":
            parts.append("".join(buf))
            buf = []
            i += 1
        else:
            buf.append(ch)
            i += 1
    parts.append("".join(buf))
    return parts


def _clamp_pm(v: float) -> int:
    return int(max(0, min(1000, round(float(v)))))


def serialize_table(
    columns: list[str],
    rows: list[list[str]],
    *,
    col_boxes: list[tuple[float, float] | None] | None = None,
    row_boxes: list[tuple[float, float] | None] | None = None,
    roles: list[str | None] | None = None,
    head_texts: list[str] | None = None,
    notes: str = "",
) -> str:
    """Serialize a faithful table into Grounded Faithful Table (GFT) text."""
    lines: list[str] = []
    col_parts = []
    for idx, c in enumerate(columns):
        cname = _esc(c.strip() or f"c{idx:02d}")
        if col_boxes and idx < len(col_boxes) and col_boxes[idx] is not None:
            x0, x1 = col_boxes[idx]
            col_parts.append(f"{cname}[{_clamp_pm(x0)}-{_clamp_pm(x1)}]")
        else:
            col_parts.append(cname)
    lines.append("COLS: " + " | ".join(col_parts))

    if head_texts and any(h.strip() for h in head_texts):
        lines.append("HEAD: " + " | ".join(_esc(h.strip()) for h in head_texts))

    ncols = len(columns)
    for r_idx, row in enumerate(rows):
        prefix = "R"
        if row_boxes and r_idx < len(row_boxes) and row_boxes[r_idx] is not None:
            y0, y1 = row_boxes[r_idx]
            prefix += f" {_clamp_pm(y0)}-{_clamp_pm(y1)}"
        if roles and r_idx < len(roles) and roles[r_idx] in VALID_ROLES and roles[r_idx] != "data":
            prefix += f" {{{roles[r_idx]}}}"
        padded = list(row[:ncols]) + [""] * max(0, ncols - len(row))
        cells_str = " | ".join(_esc(c.strip()) for c in padded)
        lines.append(f"{prefix} | {cells_str}")

    if notes and notes.strip():
        lines.append("NOTES: " + _esc(notes.strip()))
    return "\n".join(lines)


def serialize_text(
    text_lines: list[str],
    line_boxes: list[tuple[float, float] | None] | None = None,
) -> str:
    """Serialize faithful running text lines with optional y0-y1 permille boxes."""
    out: list[str] = []
    for idx, ln in enumerate(text_lines):
        if line_boxes and idx < len(line_boxes) and line_boxes[idx] is not None:
            y0, y1 = line_boxes[idx]
            out.append(f"L {_clamp_pm(y0)}-{_clamp_pm(y1)} | {_esc(ln)}")
        else:
            out.append(f"L | {_esc(ln)}")
    return "\n".join(out)


def _parse_col_spec(part: str, idx: int) -> tuple[str, tuple[int, int] | None]:
    """Parse one ``COLS:`` column entry, with or without ``[x0-x1]`` grounding."""
    p = part.strip()
    m = _COL_RE.match(p)
    if m:
        raw_x0, raw_x1 = float(m.group(2)), float(m.group(3))
        # Ignore non-permille bracketed ranges such as years "[1847-1856]"
        if raw_x0 <= 1050.0 and raw_x1 <= 1050.0:
            name = _unesc(m.group(1).strip()) or ("label" if idx == 0 else f"c{idx:02d}")
            cx0, cx1 = _clamp_pm(raw_x0), _clamp_pm(raw_x1)
            return name, ((cx0, cx1) if cx1 > cx0 else None)
    em = _EMPTY_BRACKETS_RE.match(p)
    if em:
        p = em.group(1).strip()
    name = _unesc(p) or ("label" if idx == 0 else f"c{idx:02d}")
    return name, None


def parse_table(text: str) -> dict[str, Any]:
    """Parse Grounded Faithful Table (GFT) text into structured table + boxes.

    Returns a dict with:
    - ``columns``: list[str]
    - ``col_boxes``: list[tuple[int, int] | None]
    - ``head_texts``: list[str] | None
    - ``rows``: list[list[str]]
    - ``row_boxes``: list[tuple[int, int] | None]
    - ``roles``: list[str | None]
    - ``cell_boxes``: dict[tuple[int, int], list[int]] (r_idx, c_idx) -> [x0, y0, x1, y1]
    - ``notes``: str
    """
    columns: list[str] = []
    col_boxes: list[tuple[int, int] | None] = []
    head_texts: list[str] | None = None
    rows: list[list[str]] = []
    row_boxes: list[tuple[int, int] | None] = []
    roles: list[str | None] = []
    notes_parts: list[str] = []

    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("```"):
            continue
        m_cols = _COLS_HDR_RE.match(line)
        if m_cols:
            body = m_cols.group(1).strip()
            if body and not columns:
                for idx, part in enumerate(_split_pipes(body)):
                    cname, cbox = _parse_col_spec(part, idx)
                    columns.append(cname)
                    col_boxes.append(cbox)
            continue
        m_head = _HEAD_HDR_RE.match(line)
        if m_head:
            body = m_head.group(1).strip()
            if body:
                head_texts = [_unesc(p.strip()) for p in _split_pipes(body)]
            continue
        m_notes = _NOTES_HDR_RE.match(line)
        if m_notes:
            notes_parts.append(_unesc(m_notes.group(1).strip()))
            continue
        if line.startswith("R"):
            parts = _split_pipes(line)
            if len(parts) < 2:
                continue
            prefix = parts[0].strip()
            m = _ROW_PREFIX_RE.match(prefix)
            if m is None and not line.startswith(("R ", "R|", "R\t")):
                continue
            ybox = None
            role = None
            if m:
                if m.group(1) is not None and m.group(2) is not None:
                    cy0, cy1 = _clamp_pm(float(m.group(1))), _clamp_pm(float(m.group(2)))
                    if cy1 > cy0:
                        ybox = (cy0, cy1)
                if m.group(3) is not None:
                    cand_role = m.group(3).lower()
                    if cand_role in VALID_ROLES:
                        role = cand_role
            cells = [_unesc(c.strip()) for c in parts[1:]]
            rows.append(cells)
            row_boxes.append(ybox)
            roles.append(role)

    # Infer or reconcile column count against the modal row width so a noisy COLS:
    # header never silently truncates real data columns or pads spurious empty ones.
    if rows:
        counted_rows = [r for r, role in zip(rows, roles) if role != "section" and len(r) > 0]
        if not counted_rows:
            counted_rows = [r for r in rows if len(r) > 0]
        width_counts = Counter(len(r) for r in counted_rows)
        if width_counts:
            max_cnt = max(width_counts.values())
            candidates = [w for w, cnt in width_counts.items() if cnt == max_cnt]
            if columns:
                mode_w = min(candidates, key=lambda w: (abs(w - len(columns)), -w))
            else:
                mode_w = max(candidates)
            max_nonempty_w = max(
                (
                    max((idx + 1 for idx, cell in enumerate(r) if cell.strip()), default=0)
                    for r in rows
                ),
                default=0,
            )
            if not columns:
                columns = ["label"] + [f"c{i:02d}" for i in range(1, mode_w)]
                col_boxes = [None] * mode_w
            elif len(columns) != mode_w and max_cnt / len(counted_rows) >= 0.5:
                if len(columns) > mode_w:
                    target_w = max(mode_w, min(len(columns), max_nonempty_w))
                    if target_w < len(columns):
                        # Drop consecutive duplicate (name, box) pairs first, then trim tail
                        dedup_c: list[str] = []
                        dedup_b: list[tuple[int, int] | None] = []
                        drops_left = len(columns) - target_w
                        for c_nm, c_bx in zip(columns, col_boxes):
                            if drops_left > 0 and dedup_c and c_nm == dedup_c[-1] and c_bx == dedup_b[-1]:
                                drops_left -= 1
                                continue
                            dedup_c.append(c_nm)
                            dedup_b.append(c_bx)
                        columns = dedup_c[:target_w]
                        col_boxes = dedup_b[:target_w]
                else:
                    for i in range(len(columns), mode_w):
                        columns.append(f"c{i:02d}")
                        col_boxes.append(None)
                if head_texts is not None:
                    head_texts = head_texts[: len(columns)]

    # Normalize row widths to len(columns): pad short rows, cleanly merge/clamp wide rows
    ncols = len(columns)
    norm_rows: list[list[str]] = []
    for r in rows:
        if len(r) < ncols:
            norm_rows.append(r + [""] * (ncols - len(r)))
        elif len(r) > ncols:
            if ncols == 0:
                norm_rows.append([])
            else:
                extra = [c for c in r[ncols:] if c]
                if extra:
                    base = r[ncols - 1]
                    tail = " ".join([base, *extra]) if base else " ".join(extra)
                    norm_rows.append(r[: ncols - 1] + [tail])
                else:
                    norm_rows.append(r[:ncols])
        else:
            norm_rows.append(r)

    # Compute per-cell boxes only for non-empty cells where both col_boxes[c] and row_boxes[r] exist.
    # Empty cells (including blank columns on {section} rows) must never get fake content boxes.
    cell_boxes: dict[tuple[int, int], list[int]] = {}
    for r_idx, yb in enumerate(row_boxes):
        if yb is None:
            continue
        y0, y1 = yb
        for c_idx, xb in enumerate(col_boxes):
            if xb is None:
                continue
            if not norm_rows[r_idx][c_idx].strip():
                continue
            x0, x1 = xb
            cell_boxes[(r_idx, c_idx)] = [x0, y0, x1, y1]

    return {
        "columns": columns,
        "col_boxes": col_boxes,
        "head_texts": head_texts,
        "rows": norm_rows,
        "row_boxes": row_boxes,
        "roles": roles,
        "cell_boxes": cell_boxes,
        "notes": "\n".join(notes_parts),
    }


def parse_text(text: str) -> dict[str, Any]:
    """Parse faithful running text lines with optional y0-y1 boxes."""
    lines: list[str] = []
    boxes: list[tuple[int, int] | None] = []
    for raw in (text or "").splitlines():
        ln = raw.strip()
        if not ln or ln.startswith("```"):
            continue
        if ln.startswith("L ") or ln.startswith("L|"):
            parts = _split_pipes(ln)
            m = _LINE_PREFIX_RE.match(parts[0].strip())
            ybox = None
            if m and m.group(1) is not None and m.group(2) is not None:
                cy0, cy1 = _clamp_pm(float(m.group(1))), _clamp_pm(float(m.group(2)))
                if cy1 > cy0:
                    ybox = (cy0, cy1)
            content = _unesc("|".join(parts[1:]).strip())
            lines.append(content)
            boxes.append(ybox)
        else:
            lines.append(ln)
            boxes.append(None)
    return {"lines": lines, "line_boxes": boxes}


def gft_to_diga_reading(
    parsed: dict[str, Any],
    method: dict[str, Any],
    region_box: list[float] | None = None,
) -> dict[str, Any]:
    """Convert parsed GFT output directly into dig-a's element reading structure.

    Populates per-row ``cell_boxes`` in full-page permille [0..1000] so
    ``dig-a pin REF --from-reading`` loads every cell box directly without
    running post-hoc OCR matching.
    """
    raw_rows = parsed.get("rows") or []
    raw_cols = list(parsed.get("columns") or [])
    if not raw_cols and raw_rows:
        inferred_w = max((len(r) for r in raw_rows), default=0)
        if inferred_w > 0:
            raw_cols = ["label"] + [f"c{i:02d}" for i in range(1, inferred_w)]

    used_ids: set[str] = set()
    cols = []
    for idx, name in enumerate(raw_cols):
        name_str = "" if name is None else str(name)
        base = re.sub(r"[^A-Za-z0-9_]+", "_", name_str.strip().lower()).strip("_") or f"c{idx:02d}"
        cid = base
        if cid in used_ids:
            suffix = 2
            while f"{base}_{suffix}" in used_ids:
                suffix += 1
            cid = f"{base}_{suffix}"
        used_ids.add(cid)
        cols.append({"id": cid, "name": name_str.strip() or cid})

    rx0, ry0, rx1, ry1 = region_box if (region_box and len(region_box) == 4) else (0.0, 0.0, 1000.0, 1000.0)
    rw = max(1.0, rx1 - rx0)
    rh = max(1.0, ry1 - ry0)

    def _to_page_pm(b: list[float]) -> list[float]:
        return [
            round(rx0 + b[0] * rw / 1000.0, 1),
            round(ry0 + b[1] * rh / 1000.0, 1),
            round(rx0 + b[2] * rw / 1000.0, 1),
            round(ry0 + b[3] * rh / 1000.0, 1),
        ]

    def _to_page_poly(poly: list[list[float]]) -> list[list[float]]:
        return [
            [
                round(rx0 + float(p[0]) * rw / 1000.0, 1),
                round(ry0 + float(p[1]) * rh / 1000.0, 1),
            ]
            for p in poly
        ]

    raw_boxes: dict[tuple[int, int], list[float]] = parsed.get("cell_boxes") or {}
    raw_polys: dict[tuple[int, int], list[list[float]]] = parsed.get("cell_polys") or {}
    rows_out = []
    cell_boxes_named: dict[str, dict[str, list[float]]] = {}
    cell_polys_named: dict[str, dict[str, list[list[float]]]] = {}
    for r_idx, row in enumerate(raw_rows):
        rid = f"r{r_idx + 1:03d}"
        rcells = {
            cols[c_idx]["id"]: (row[c_idx] if c_idx < len(row) else "")
            for c_idx in range(len(cols))
        }
        rboxes: dict[str, list[float]] = {}
        rpolys: dict[str, list[list[float]]] = {}
        for c_idx in range(len(cols)):
            cid = cols[c_idx]["id"]
            if not str(rcells[cid] or "").strip():
                continue
            box = raw_boxes.get((r_idx, c_idx))
            if box is not None and len(box) == 4:
                pb = _to_page_pm(box)
                rboxes[cid] = pb
                cell_boxes_named.setdefault(rid, {})[cid] = pb
            poly = raw_polys.get((r_idx, c_idx))
            if poly and len(poly) >= 3:
                pp = _to_page_poly(poly)
                rpolys[cid] = pp
                cell_polys_named.setdefault(rid, {})[cid] = pp
        r_entry: dict[str, Any] = {"id": rid, "cells": rcells}
        if rboxes:
            r_entry["cell_boxes"] = rboxes
        if rpolys:
            r_entry["cell_polys"] = rpolys
        rows_out.append(r_entry)

    out_rd: dict[str, Any] = {
        "columns": cols,
        "rows": rows_out,
        "notes": parsed.get("notes", ""),
        "method": method,
        "boxes": cell_boxes_named,
        "roles": {
            f"r{i + 1:03d}": r
            for i, r in enumerate(parsed.get("roles") or [])
            if r in VALID_ROLES and r != "data"
        },
        "head_texts": parsed.get("head_texts"),
    }
    if cell_polys_named:
        out_rd["polys"] = cell_polys_named
    return out_rd


TABLE_PROMPT = (
    "Transcribe this scanned table faithfully in Grounded Faithful Table (GFT) format.\n"
    "Rules:\n"
    "- Emit COLS: with each column id and its horizontal permille span [x0-x1].\n"
    "- Emit R y0-y1 (vertical permille span) and optional {section|total|subtotal|item|head|carried|mean} for each printed row.\n"
    "- Keep every digit, decimal, footnote key (e.g. 1), ^1^, *, †), dash (-), empty cell, ditto mark (», Idem.), and exact printed spelling/accents.\n"
    "- Never compute, correct misprints, or modernize spelling. Write ▣ for inline symbols/pictures.\n"
    "- Expand braces onto each enclosed line without writing { or }."
)

TEXT_PROMPT = (
    "Transcribe every printed line faithfully in Grounded Faithful Text format (L y0-y1 | text).\n"
    "Preserve exact printed dashes (—, –, -), leader dots, accents, spelling, footnote keys, and ▣ for inline pictures."
)

ARBITRATE_PROMPT = (
    "Read this high-resolution zoomed crop of a single historical table cell faithfully.\n"
    "Return ONLY the exact printed cell string (empty if blank, '-' if dash/dots, preserve footnote keys like '2) 451' or '^1^ 12', ditto marks '»', accents, and exact digits). Never guess or correct misprints."
)


# ---------------------------------------------------------------------------
# Task E: Native Page Blocks, Nested Groups, Figures & LaTeX Math
# ---------------------------------------------------------------------------

BLOCK_ROLES = frozenset(
    {
        "running-head",
        "page-number",
        "heading",
        "paragraph",
        "display",
        "example",
        "answer",
        "list-item",
        "footnote",
        "caption",
        "signature",
        "table",
        "figure",
        "other",
    }
)

_BLOCK_ROLE_ALIAS = {
    "header": "running-head",
    "running head": "running-head",
    "title": "heading",
    "section-heading": "heading",
    "equation": "display",
    "formula": "display",
    "problem": "example",
    "exercise": "example",
    "text": "paragraph",
    "page number": "page-number",
    "note": "footnote",
    "list": "list-item",
}

_BOX4_RE = r"\[\s*(\d{1,4}(?:\.\d+)?)\s*,\s*(\d{1,4}(?:\.\d+)?)\s*,\s*(\d{1,4}(?:\.\d+)?)\s*,\s*(\d{1,4}(?:\.\d+)?)\s*\]"
_BLOCK_HDR_RE = re.compile(
    rf"^B\s+([A-Za-z][A-Za-z0-9_-]*)(?:\s*{_BOX4_RE})?(?:\s*\{{part=([^}}\s]+)\}})?\s*$"
)
_GROUP_HDR_RE = re.compile(rf"^G(?:\s*{_BOX4_RE})?\s*$")
_PIC_HDR_RE = re.compile(rf"^PIC(?:\s*{_BOX4_RE})?\s*$")
_FIG_HDR_RE = re.compile(rf"^FIG(?:\s+([^\[\s|][^\[|]*?))?(?:\s*{_BOX4_RE})?\s*$")
_CAP_HDR_RE = re.compile(rf"^CAP(?:\s*{_BOX4_RE})?\s*$")
_LBL_HDR_RE = re.compile(rf"^LBL(?:\s*{_BOX4_RE})?\s*$")


def _norm_block_role(role: Any) -> str:
    r = str(role or "").strip().lower().replace("_", "-")
    r = _BLOCK_ROLE_ALIAS.get(r, r)
    return r if r in BLOCK_ROLES else "other"


def _norm_box4(box: Any) -> list[int] | None:
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None
    try:
        x0, y0, x1, y1 = (_clamp_pm(float(v)) for v in box)
    except (TypeError, ValueError):
        return None
    if x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1, y1]


def _fmt_box4(box: list[int] | None) -> str:
    if box is None:
        return ""
    return f"[{box[0]},{box[1]},{box[2]},{box[3]}]"


def _parse_box4_groups(m: re.Match[str], start_group: int) -> list[int] | None:
    if m.group(start_group) is None:
        return None
    return _norm_box4(
        [
            float(m.group(start_group)),
            float(m.group(start_group + 1)),
            float(m.group(start_group + 2)),
            float(m.group(start_group + 3)),
        ]
    )


def _emit_tagged_text(lines: list[str], header: str, text: str) -> None:
    """Emit ``header | line0`` followed by ``| lineK`` continuation lines without backslash escaping."""
    clean = (text or "").replace("\r\n", "\n").replace("\r", "")
    parts = clean.split("\n")
    first = parts[0]
    lines.append(f"{header} | {first}" if first != "" else f"{header} |")
    for cont in parts[1:]:
        lines.append(f"| {cont}" if cont != "" else "|")


def _split_first_pipe(raw_line: str) -> tuple[str, str] | None:
    idx = raw_line.find("|")
    if idx < 0:
        return None
    prefix = raw_line[:idx].strip()
    rest = raw_line[idx + 1 :]
    if rest.startswith(" "):
        rest = rest[1:]
    return prefix, rest


def _extract_block_text(item: dict[str, Any]) -> str:
    """Prefer faithful marked text (preserving LaTeX, smallcaps, ▣) over plain text."""
    mk = item.get("marked")
    if isinstance(mk, dict):
        mk_val = mk.get("text")
        if isinstance(mk_val, str) and mk_val != "":
            return mk_val
    elif isinstance(mk, str) and mk != "":
        return mk
    txt = item.get("text")
    if isinstance(txt, str):
        return txt
    cells = item.get("cells")
    if isinstance(cells, dict):
        val = cells.get("text")
        if isinstance(val, str):
            return val
    return ""


def _norm_group_path(raw_path: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not raw_path:
        return out
    for g in raw_path:
        if isinstance(g, str):
            lbl = " ".join(g.split()).strip()
            if lbl:
                out.append({"label": lbl, "box": None})
        elif isinstance(g, dict):
            lbl = " ".join(str(g.get("label") or "").split()).strip()
            if not lbl:
                continue
            box = _norm_box4(g.get("box"))
            if box is None and isinstance(g.get("box_2d"), (list, tuple)) and len(g["box_2d"]) == 4:
                y0, x0, y1, x1 = g["box_2d"]
                box = _norm_box4([x0, y0, x1, y1])
            out.append({"label": lbl, "box": box})
    return out


def _flatten_blocks_input(items: list[dict[str, Any]], prefix: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten nested group dicts into ordered leaf blocks carrying normalized group paths."""
    flat: list[dict[str, Any]] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        children = item.get("blocks")
        role_raw = str(item.get("role") or item.get("kind") or "").strip().lower()
        if isinstance(children, list) and (role_raw == "group" or not _extract_block_text(item).strip()):
            lbl = " ".join(str(item.get("label") or item.get("text") or "group").split()).strip() or "group"
            box = _norm_box4(item.get("box"))
            if box is None and isinstance(item.get("box_2d"), (list, tuple)) and len(item["box_2d"]) == 4:
                y0, x0, y1, x1 = item["box_2d"]
                box = _norm_box4([x0, y0, x1, y1])
            flat.extend(_flatten_blocks_input(children, [*prefix, {"label": lbl, "box": box}]))
            continue
        own_path = _norm_group_path(item.get("group") if "group" in item else item.get("path"))
        box = _norm_box4(item.get("box"))
        if box is None and isinstance(item.get("box_2d"), (list, tuple)) and len(item["box_2d"]) == 4:
            y0, x0, y1, x1 = item["box_2d"]
            box = _norm_box4([x0, y0, x1, y1])
        pics_out: list[dict[str, Any]] = []
        raw_pics = item.get("pictures")
        if isinstance(raw_pics, dict):
            raw_pics = raw_pics.get("text") or []
        for pc in raw_pics or []:
            if isinstance(pc, (list, tuple)) and len(pc) == 4:
                pbox = _norm_box4(pc)
                if pbox is not None:
                    pics_out.append({"box": pbox, "shows": None})
            elif isinstance(pc, dict):
                pbox = _norm_box4(pc.get("box"))
                if pbox is None and isinstance(pc.get("box_2d"), (list, tuple)) and len(pc["box_2d"]) == 4:
                    y0, x0, y1, x1 = pc["box_2d"]
                    pbox = _norm_box4([x0, y0, x1, y1])
                shows = str(pc.get("shows") or "").strip() or None
                if pbox is not None or shows is not None:
                    pics_out.append({"box": pbox, "shows": shows})
        entry: dict[str, Any] = {
            "role": _norm_block_role(item.get("role") or item.get("kind")),
            "text": _extract_block_text(item),
            "box": box,
            "group": [*prefix, *own_path],
        }
        part = str(item.get("part") or "").strip() or None
        if part:
            entry["part"] = part
        if pics_out:
            entry["pictures"] = pics_out
        flat.append(entry)
    return flat


def encode_blocks(blocks_payload: dict[str, Any] | list[dict[str, Any]]) -> str:
    """Serialize page blocks, nested groups, inline pictures, and figures into compact GFT-Blocks text.

    Preserves marked text verbatim (LaTeX ``$$...$$``, ``$...$``, smallcaps, ``▣``) without
    backslash escaping by using ``| `` continuation lines for multi-line content.
    """
    if isinstance(blocks_payload, list):
        payload: dict[str, Any] = {"blocks": blocks_payload, "figures": [], "notes": ""}
    else:
        payload = blocks_payload or {}

    flat_blocks = _flatten_blocks_input(list(payload.get("blocks") or []), [])
    lines: list[str] = []
    open_groups: list[tuple[str, tuple[int, ...] | None]] = []

    for blk in flat_blocks:
        target_groups = [
            (g["label"], tuple(g["box"]) if g["box"] is not None else None)
            for g in blk["group"]
        ]
        common = 0
        while (
            common < len(open_groups)
            and common < len(target_groups)
            and open_groups[common] == target_groups[common]
        ):
            common += 1
        for _ in range(len(open_groups) - common):
            lines.append("/G")
        open_groups = open_groups[:common]
        for lbl, btuple in target_groups[common:]:
            gbox = list(btuple) if btuple is not None else None
            ghdr = f"G {_fmt_box4(gbox)}" if gbox is not None else "G"
            lines.append(f"{ghdr} | {lbl}")
            open_groups.append((lbl, btuple))

        bhdr = f"B {blk['role']}"
        if blk["box"] is not None:
            bhdr += f" {_fmt_box4(blk['box'])}"
        if blk.get("part"):
            bhdr += f" {{part={blk['part']}}}"
        _emit_tagged_text(lines, bhdr, blk["text"])

        for pc in blk.get("pictures") or []:
            phdr = f"PIC {_fmt_box4(pc['box'])}" if pc.get("box") is not None else "PIC"
            if pc.get("shows"):
                shows_clean = " ".join(str(pc["shows"]).split())
                lines.append(f"{phdr} | {shows_clean}")
            else:
                lines.append(phdr)

    for _ in range(len(open_groups)):
        lines.append("/G")

    for fig in payload.get("figures") or []:
        if not isinstance(fig, dict):
            continue
        num = str(fig.get("number") or "").strip() or None
        fbox = _norm_box4(fig.get("box"))
        if fbox is None and isinstance(fig.get("box_2d"), (list, tuple)) and len(fig["box_2d"]) == 4:
            y0, x0, y1, x1 = fig["box_2d"]
            fbox = _norm_box4([x0, y0, x1, y1])
        fhdr_parts = ["FIG"]
        if num:
            fhdr_parts.append(" ".join(num.split()))
        if fbox is not None:
            fhdr_parts.append(_fmt_box4(fbox))
        lines.append(" ".join(fhdr_parts))

        cap = fig.get("caption_marked") or fig.get("caption")
        if isinstance(cap, str) and cap.strip():
            cbox = _norm_box4(fig.get("caption_box"))
            if cbox is None and isinstance(fig.get("caption_box_2d"), (list, tuple)) and len(fig["caption_box_2d"]) == 4:
                y0, x0, y1, x1 = fig["caption_box_2d"]
                cbox = _norm_box4([x0, y0, x1, y1])
            chdr = f"CAP {_fmt_box4(cbox)}" if cbox is not None else "CAP"
            _emit_tagged_text(lines, chdr, cap.strip())

        shows = fig.get("shows")
        if isinstance(shows, str) and shows.strip():
            _emit_tagged_text(lines, "SHOW", shows.strip())

        for lb in fig.get("labels") or []:
            if isinstance(lb, str):
                ltxt = lb.strip()
                lbox = None
            elif isinstance(lb, dict):
                ltxt = str(lb.get("marked") or lb.get("text") or "").strip()
                lbox = _norm_box4(lb.get("box"))
                if lbox is None and isinstance(lb.get("box_2d"), (list, tuple)) and len(lb["box_2d"]) == 4:
                    y0, x0, y1, x1 = lb["box_2d"]
                    lbox = _norm_box4([x0, y0, x1, y1])
            else:
                continue
            if not ltxt:
                continue
            lhdr = f"LBL {_fmt_box4(lbox)}" if lbox is not None else "LBL"
            _emit_tagged_text(lines, lhdr, ltxt)

        lines.append("/FIG")

    notes = str(payload.get("notes") or "").strip()
    if notes:
        _emit_tagged_text(lines, "NOTES", notes)

    return "\n".join(lines)


def parse_blocks(text: str) -> dict[str, Any]:
    """Parse GFT-Blocks text into structured ``blocks``, ``groups``, ``figures``, and ``notes``."""
    blocks_out: list[dict[str, Any]] = []
    groups_out: list[dict[str, Any]] = []
    figures_out: list[dict[str, Any]] = []
    notes_lines: list[str] = []

    group_stack: list[dict[str, Any]] = []
    group_rec_stack: list[dict[str, Any]] = []
    cur_fig: dict[str, Any] | None = None
    # Active multi-line receiver: (owner_kind, target_dict, key) or ("notes", None, None)
    active_text: tuple[str, dict[str, Any] | None, str | None] | None = None

    def _close_fig() -> None:
        nonlocal cur_fig, active_text
        if cur_fig is not None:
            figures_out.append(cur_fig)
            cur_fig = None
            if active_text and active_text[0] in ("cap", "show", "lbl"):
                active_text = None

    for raw in (text or "").replace("\r\n", "\n").replace("\r", "").split("\n"):
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("```"):
            continue

        # Multi-line continuation line starting with '|'
        lstrip = raw.lstrip()
        if lstrip.startswith("|") and active_text is not None:
            cont = lstrip[1:]
            if cont.startswith(" "):
                cont = cont[1:]
            kind, target, key = active_text
            if kind == "notes":
                notes_lines.append(cont)
            elif target is not None and key is not None:
                prev = target.get(key) or ""
                target[key] = f"{prev}\n{cont}"
            continue

        if stripped == "/G":
            if group_stack:
                group_stack.pop()
                group_rec_stack.pop()
            active_text = None
            continue

        if stripped == "/FIG":
            _close_fig()
            active_text = None
            continue

        if stripped.startswith("G ") or stripped.startswith("G[") or stripped.startswith("G|"):
            sp = _split_first_pipe(lstrip)
            if sp is not None:
                prefix, label = sp
                m = _GROUP_HDR_RE.match(prefix)
                if m is not None:
                    _close_fig()
                    gbox = _parse_box4_groups(m, 1)
                    g_desc = {"label": label.strip() or "group", "box": gbox}
                    g_rec = {
                        "label": g_desc["label"],
                        "box": gbox,
                        "depth": len(group_stack),
                        "blocks": [],
                    }
                    group_stack.append(g_desc)
                    group_rec_stack.append(g_rec)
                    groups_out.append(g_rec)
                    active_text = None
                    continue

        if stripped.startswith("B "):
            sp = _split_first_pipe(lstrip)
            if sp is not None:
                prefix, content = sp
                m = _BLOCK_HDR_RE.match(prefix)
                if m is not None:
                    _close_fig()
                    role = _norm_block_role(m.group(1))
                    bbox = _parse_box4_groups(m, 2)
                    part = m.group(6).strip() if m.group(6) else None
                    blk: dict[str, Any] = {
                        "role": role,
                        "text": content,
                        "box": bbox,
                        "group": [dict(g) for g in group_stack],
                    }
                    if part:
                        blk["part"] = part
                    b_idx = len(blocks_out)
                    blocks_out.append(blk)
                    for g_rec in group_rec_stack:
                        g_rec["blocks"].append(b_idx)
                    active_text = ("block", blk, "text")
                    continue

        if stripped.startswith("PIC") and (stripped == "PIC" or stripped[3] in (" ", "[", "|")):
            sp = _split_first_pipe(lstrip)
            if sp is not None:
                prefix, shows_s = sp
                shows = shows_s.strip() or None
            else:
                prefix, shows = stripped, None
            m = _PIC_HDR_RE.match(prefix)
            if m is not None and blocks_out:
                pbox = _parse_box4_groups(m, 1)
                if pbox is not None or shows is not None:
                    blocks_out[-1].setdefault("pictures", []).append({"box": pbox, "shows": shows})
                active_text = None
                continue

        if stripped == "FIG" or stripped.startswith("FIG "):
            m = _FIG_HDR_RE.match(stripped)
            if m is not None:
                _close_fig()
                num = m.group(1).strip() if m.group(1) else None
                fbox = _parse_box4_groups(m, 2)
                cur_fig = {
                    "number": num,
                    "box": fbox,
                    "caption": None,
                    "caption_box": None,
                    "shows": None,
                    "labels": [],
                }
                active_text = None
                continue

        if cur_fig is not None and (stripped.startswith("CAP ") or stripped.startswith("CAP[") or stripped.startswith("CAP|")):
            sp = _split_first_pipe(lstrip)
            if sp is not None:
                prefix, content = sp
                m = _CAP_HDR_RE.match(prefix)
                if m is not None:
                    cur_fig["caption_box"] = _parse_box4_groups(m, 1)
                    cur_fig["caption"] = content
                    active_text = ("cap", cur_fig, "caption")
                    continue

        if cur_fig is not None and (stripped.startswith("SHOW ") or stripped.startswith("SHOW|")):
            sp = _split_first_pipe(lstrip)
            if sp is not None and sp[0] == "SHOW":
                cur_fig["shows"] = sp[1]
                active_text = ("show", cur_fig, "shows")
                continue

        if cur_fig is not None and (stripped.startswith("LBL ") or stripped.startswith("LBL[") or stripped.startswith("LBL|")):
            sp = _split_first_pipe(lstrip)
            if sp is not None:
                prefix, content = sp
                m = _LBL_HDR_RE.match(prefix)
                if m is not None:
                    lbl_obj: dict[str, Any] = {
                        "text": content,
                        "box": _parse_box4_groups(m, 1),
                    }
                    cur_fig["labels"].append(lbl_obj)
                    active_text = ("lbl", lbl_obj, "text")
                    continue

        if stripped.startswith("NOTES ") or stripped.startswith("NOTES|") or stripped.startswith("NOTES:"):
            _close_fig()
            if "|" in lstrip:
                sp = _split_first_pipe(lstrip)
                if sp is not None and sp[0] == "NOTES":
                    notes_lines.append(sp[1])
                    active_text = ("notes", None, None)
                    continue
            else:
                notes_lines.append(stripped.split(":", 1)[1].strip())
                active_text = ("notes", None, None)
                continue

    _close_fig()
    return {
        "blocks": blocks_out,
        "groups": groups_out,
        "figures": figures_out,
        "notes": "\n".join(notes_lines),
    }


def _xyxy_to_box2d(box: list[int] | list[float] | None) -> list[int] | None:
    b = _norm_box4(box)
    if b is None:
        return None
    return [b[1], b[0], b[3], b[2]]


def blocks_to_diga_got(parsed: dict[str, Any]) -> dict[str, Any]:
    """Convert ``parse_blocks`` output into the nested dict expected by ``diga.blocks.parse``."""
    root_blocks: list[dict[str, Any]] = []
    open_stack: list[tuple[tuple[str, tuple[int, ...] | None], dict[str, Any]]] = []

    for blk in parsed.get("blocks") or []:
        path = blk.get("group") or []
        keys = [
            (str(g.get("label") or "group"), tuple(g["box"]) if g.get("box") else None)
            for g in path
        ]
        common = 0
        while common < len(open_stack) and common < len(keys) and open_stack[common][0] == keys[common]:
            common += 1
        open_stack = open_stack[:common]
        for idx in range(common, len(keys)):
            g = path[idx]
            node: dict[str, Any] = {
                "role": "group",
                "label": str(g.get("label") or "group"),
                "blocks": [],
            }
            b2d = _xyxy_to_box2d(g.get("box"))
            if b2d is not None:
                node["box_2d"] = b2d
            parent_list = open_stack[-1][1]["blocks"] if open_stack else root_blocks
            parent_list.append(node)
            open_stack.append((keys[idx], node))

        leaf: dict[str, Any] = {
            "role": blk.get("role") or "other",
            "text": blk.get("text") or "",
        }
        b2d = _xyxy_to_box2d(blk.get("box"))
        if b2d is not None:
            leaf["box_2d"] = b2d
        if blk.get("part"):
            leaf["part"] = blk["part"]
        if blk.get("pictures"):
            pics = []
            for pc in blk["pictures"]:
                pb2d = _xyxy_to_box2d(pc.get("box"))
                if pb2d is not None:
                    p_entry: dict[str, Any] = {"box_2d": pb2d}
                    if pc.get("shows"):
                        p_entry["shows"] = pc["shows"]
                    pics.append(p_entry)
            if pics:
                leaf["pictures"] = pics
        parent_list = open_stack[-1][1]["blocks"] if open_stack else root_blocks
        parent_list.append(leaf)

    figs_out: list[dict[str, Any]] = []
    for fig in parsed.get("figures") or []:
        f_entry: dict[str, Any] = {
            "number": fig.get("number"),
            "caption": fig.get("caption"),
            "shows": fig.get("shows"),
            "labels": [],
        }
        fb2d = _xyxy_to_box2d(fig.get("box"))
        if fb2d is not None:
            f_entry["box_2d"] = fb2d
        cb2d = _xyxy_to_box2d(fig.get("caption_box"))
        if cb2d is not None:
            f_entry["caption_box_2d"] = cb2d
        for lb in fig.get("labels") or []:
            lb_entry: dict[str, Any] = {"text": lb.get("text") or ""}
            lb2d = _xyxy_to_box2d(lb.get("box"))
            if lb2d is not None:
                lb_entry["box_2d"] = lb2d
            f_entry["labels"].append(lb_entry)
        figs_out.append(f_entry)

    return {
        "blocks": root_blocks,
        "figures": figs_out,
        "notes": parsed.get("notes") or "",
    }


BLOCKS_PROMPT = (
    "Read this scanned page as ordered printed blocks, nested groups, and figures.\n"
    "Rules:\n"
    "- Emit G [x0,y0,x1,y1] | label to open a visual group (column, article, boxed table+notes) and /G to close it.\n"
    "- Emit B role [x0,y0,x1,y1] | text for each block in reading order; roles: running-head, page-number, heading, paragraph, display, example, answer, list-item, footnote, caption, signature, table, figure, other.\n"
    "- Use continuation lines starting with '| ' for multi-line blocks; keep exact LaTeX math ($$...$$ with \\tag{n} for displays, $...$ inline), [text]{.smallcaps}, **bold**, *italic*, and ▣ for inline symbols/pictures (followed by PIC [x0,y0,x1,y1]).\n"
    "- Emit B table [x0,y0,x1,y1] | ▦ as a placeholder for recorded data tables.\n"
    "- Emit standalone figures as FIG [num] [x0,y0,x1,y1] with optional CAP [box] | text, SHOW | description, and LBL [box] | text lines, closed by /FIG.\n"
    "- All coordinates are integer permille [0..1000] relative to the image."
)


# ---------------------------------------------------------------------------
# Task F: Native Multi-Row Printed Headers, Spans & Row Roles
# ---------------------------------------------------------------------------

STRUCTURE_ALIGN = frozenset({"centre", "left", "right"})
_ALIGN_ALIAS = {
    "centre": "centre",
    "center": "centre",
    "c": "centre",
    "left": "left",
    "l": "left",
    "right": "right",
    "r": "right",
}
_STRUCT_HDR_LINE_RE = re.compile(r"^\^(\d+)(?:-(\d+))?\s+(.*)$")
_ID_SEQ_RE = re.compile(r"^([A-Za-z_]+)(\d+)$")


def _extract_col_ids(columns: list[str] | list[dict[str, Any]] | None) -> list[str]:
    if not columns:
        return []
    out: list[str] = []
    for c in columns:
        if isinstance(c, dict):
            cid = str(c.get("id") or "").strip()
        else:
            cid = str(c or "").strip()
        if cid:
            out.append(cid)
    return out


def _span_col_spec(cols: list[str]) -> str:
    return cols[0] if len(cols) == 1 else f"{cols[0]}..{cols[-1]}"


def _expand_seq_range(first: str, last: str, ordered: list[str] | None) -> list[str]:
    if first == last:
        if ordered and first not in ordered:
            return []
        return [first]
    if ordered:
        if first not in ordered or last not in ordered:
            return []
        i, j = ordered.index(first), ordered.index(last)
        if j < i:
            i, j = j, i
        return ordered[i : j + 1]
    m1 = _ID_SEQ_RE.match(first)
    m2 = _ID_SEQ_RE.match(last)
    if m1 and m2 and m1.group(1) == m2.group(1):
        prefix = m1.group(1)
        a, b = int(m1.group(2)), int(m2.group(2))
        if b < a:
            a, b = b, a
        width = len(m1.group(2)) if len(m1.group(2)) == len(m2.group(2)) else 0
        if b - a <= 200:
            return [f"{prefix}{k:0{width}d}" if width else f"{prefix}{k}" for k in range(a, b + 1)]
    return [first, last]


def format_structure_context(
    columns: list[str] | list[dict[str, Any]],
    rows: dict[str, dict[str, Any]] | list[dict[str, Any]] | list[list[str]],
    *,
    row_ids: list[str] | None = None,
    max_cell_chars: int = 28,
) -> str:
    """Render a compact table grid summary (column ids and row ids/cell previews) for Task F prompts."""
    col_ids = _extract_col_ids(columns)
    lines = ["COLUMNS: " + " | ".join(col_ids)]

    def _preview(val: Any) -> str:
        s = " ".join(str(val or "").replace("|", "/").split())
        if len(s) > max_cell_chars:
            return s[: max(1, max_cell_chars - 1)].rstrip() + "…"
        return s

    if isinstance(rows, dict):
        order = list(row_ids) if row_ids is not None else list(rows.keys())
        for rid in order:
            rcells = rows.get(rid) or {}
            vals = [_preview(rcells.get(cid, "")) for cid in col_ids]
            lines.append(f"{rid} | " + " | ".join(vals))
    elif isinstance(rows, list):
        for idx, row in enumerate(rows):
            if isinstance(row, dict):
                rid = str(row.get("id") or (row_ids[idx] if row_ids and idx < len(row_ids) else f"r{idx + 1:03d}"))
                rcells = row.get("cells") if isinstance(row.get("cells"), dict) else row
                vals = [_preview(rcells.get(cid, "")) for cid in col_ids]
            else:
                rid = row_ids[idx] if row_ids and idx < len(row_ids) else f"r{idx + 1:03d}"
                vals = [_preview(row[ci] if ci < len(row) else "") for ci in range(len(col_ids))]
            lines.append(f"{rid} | " + " | ".join(vals))
    return "\n".join(lines)


def build_structure_prompt(
    columns: list[str] | list[dict[str, Any]],
    rows: dict[str, dict[str, Any]] | list[dict[str, Any]] | list[list[str]],
    *,
    row_ids: list[str] | None = None,
    max_cell_chars: int = 28,
) -> str:
    """Build the full Task F prompt combining rules with the table's exact column and row grid."""
    ctx = format_structure_context(columns, rows, row_ids=row_ids, max_cell_chars=max_cell_chars)
    return f"{STRUCTURE_PROMPT}\n\n{ctx}"


def encode_structure(
    state: dict[str, Any],
    pin_or_header_info: dict[str, Any] | None = None,
    *,
    columns: list[str] | list[dict[str, Any]] | None = None,
    row_ids: list[str] | None = None,
) -> str:
    """Serialize table multi-row headers, row roles, and cell/brace spans into structure DSL text.

    Output lines match ``diga.structure.parse_structure`` syntax so predictions plug directly
    into dig-a's structure workflow without conversion loss.
    """
    info = pin_or_header_info or {}
    col_ids = _extract_col_ids(
        columns if columns is not None else (state.get("columns") or info.get("columns"))
    )
    col_pos = {cid: idx for idx, cid in enumerate(col_ids)}

    if row_ids is not None:
        r_order = list(row_ids)
    elif isinstance(state.get("rows"), dict):
        r_order = list(state["rows"].keys())
    elif isinstance(state.get("rows"), list) and state["rows"] and isinstance(state["rows"][0], str):
        r_order = list(state["rows"])
    elif isinstance(state.get("row_ids"), list):
        r_order = list(state["row_ids"])
    elif isinstance(info.get("row_ids"), list):
        r_order = list(info["row_ids"])
    else:
        r_order = []
    row_pos = {rid: idx for idx, rid in enumerate(r_order)}

    raw_header = state.get("header")
    if raw_header is None:
        raw_header = info.get("header") or info.get("cells") or []

    header_cells: list[dict[str, Any]] = []
    for h in raw_header or []:
        if not isinstance(h, dict):
            continue
        hcols = [str(c).strip() for c in (h.get("cols") or []) if str(c).strip()]
        if col_pos:
            hcols = [c for c in hcols if c in col_pos]
        if not hcols:
            continue
        lv = h.get("levels") or [1, 1]
        top = int(lv[0])
        bottom = int(lv[1]) if len(lv) >= 2 else top
        if top < 1 or bottom < top:
            continue
        htext = " ".join(str(h.get("text") or "").replace("\r", " ").replace("\n", " ").split())
        header_cells.append({"text": htext, "cols": hcols, "levels": [top, bottom]})

    header_cells.sort(
        key=lambda h: (
            h["levels"][0],
            col_pos.get(h["cols"][0], 10**6),
            h["levels"][1],
            len(h["cols"]),
            h["text"],
        )
    )

    lines: list[str] = []
    for h in header_cells:
        top, bottom = h["levels"]
        lv_s = f"^{top}" if bottom == top else f"^{top}-{bottom}"
        lines.append(f"{lv_s} {h['text']} = {_span_col_spec(h['cols'])}")

    raw_roles = state.get("roles")
    roles_items: list[tuple[str, str, bool]] = []
    if isinstance(raw_roles, dict):
        ordered_rids = [r for r in r_order if r in raw_roles] + [
            r for r in sorted(raw_roles.keys()) if r not in row_pos
        ]
        for rid in ordered_rids:
            val = raw_roles[rid]
            if isinstance(val, dict):
                rname = str(val.get("role") or "").strip().lower()
                wide = bool(val.get("wide"))
            else:
                rname = str(val or "").strip().lower()
                wide = False
            if rname in VALID_ROLES:
                roles_items.append((rid, rname, wide))
    elif isinstance(raw_roles, list):
        for idx, val in enumerate(raw_roles):
            rid = r_order[idx] if idx < len(r_order) else f"r{idx + 1:03d}"
            if isinstance(val, dict):
                rname = str(val.get("role") or "").strip().lower()
                wide = bool(val.get("wide"))
            else:
                rname = str(val or "").strip().lower()
                wide = False
            if rname in VALID_ROLES and rname != "data":
                roles_items.append((rid, rname, wide))

    for rid, rname, wide in roles_items:
        lines.append(f"role {rid} {rname}" + (" wide" if wide else ""))

    raw_spans = state.get("spans")
    spans_by_row: dict[str, list[dict[str, Any]]] = {}
    if isinstance(raw_spans, dict):
        for rid, ss in raw_spans.items():
            if isinstance(ss, list):
                spans_by_row[str(rid)] = [s for s in ss if isinstance(s, dict)]
    elif isinstance(raw_spans, list):
        for s in raw_spans:
            if isinstance(s, dict) and s.get("row"):
                spans_by_row.setdefault(str(s["row"]), []).append(s)

    ordered_span_rids = [r for r in r_order if r in spans_by_row] + [
        r for r in sorted(spans_by_row.keys()) if r not in row_pos
    ]
    for rid in ordered_span_rids:
        row_spans = sorted(
            spans_by_row[rid],
            key=lambda s: (
                col_pos.get((s.get("cols") or [""])[0], 10**6),
                len(s.get("cols") or []),
            ),
        )
        for s in row_spans:
            scols = [str(c).strip() for c in (s.get("cols") or []) if str(c).strip()]
            if col_pos:
                scols = [c for c in scols if c in col_pos]
            if not scols:
                continue
            anchor = str(s.get("anchor") or scols[0]).strip()
            if anchor not in scols:
                anchor = scols[0]
            align_raw = str(s.get("align") or "").strip().lower()
            align = _ALIGN_ALIAS.get(align_raw) if align_raw else None
            down = [str(r).strip() for r in (s.get("down") or []) if str(r).strip()]
            if row_pos:
                down = [r for r in down if r in row_pos]
            parts = ["span", rid, _span_col_spec(scols)]
            if align:
                parts.append(align)
            if anchor != scols[0]:
                parts.append(f"@{anchor}")
            if down:
                parts.extend(["through", down[-1]])
            lines.append(" ".join(parts))

    return "\n".join(lines)


def parse_structure(
    text: str,
    *,
    columns: list[str] | list[dict[str, Any]] | None = None,
    row_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Parse Task F structure DSL text into dig-a ``header``, ``roles``, and ``spans`` dicts."""
    col_ids = _extract_col_ids(columns)
    ordered_cols = col_ids or None
    ordered_rows = list(row_ids) if row_ids else None

    header_out: list[dict[str, Any]] = []
    roles_out: dict[str, dict[str, Any]] = {}
    spans_out: dict[str, list[dict[str, Any]]] = {}

    for raw in (text or "").splitlines():
        line = re.split(r"\s{2,}#", raw)[0].strip()
        if not line or line.startswith("#") or line.startswith("```"):
            continue

        if line.startswith("^"):
            m = _STRUCT_HDR_LINE_RE.match(line)
            if not m:
                continue
            top = int(m.group(1))
            bottom = int(m.group(2) or top)
            if top < 1 or bottom < top:
                continue
            htext, sep, spec = m.group(3).rpartition("=")
            if not sep or not spec.strip():
                continue
            first_c, _, last_c = spec.strip().partition("..")
            first_c = first_c.strip()
            last_c = (last_c or first_c).strip()
            if not first_c:
                continue
            cols = _expand_seq_range(first_c, last_c, ordered_cols)
            if not cols:
                continue
            header_out.append({"text": htext.strip(), "cols": cols, "levels": [top, bottom]})
            continue

        toks = line.split()
        if len(toks) < 3:
            continue
        kind = toks[0].lower()

        if kind == "role" and len(toks) in (3, 4):
            rid = toks[1]
            if ordered_rows and rid not in ordered_rows:
                continue
            rname = toks[2].lower()
            if rname not in VALID_ROLES:
                continue
            wide = len(toks) == 4 and toks[3].lower() == "wide"
            roles_out[rid] = {"role": rname, "wide": wide}
            continue

        if kind == "span":
            rid = toks[1]
            if ordered_rows and rid not in ordered_rows:
                continue
            first_c, _, last_c = toks[2].partition("..")
            first_c = first_c.strip()
            last_c = (last_c or first_c).strip()
            cols = _expand_seq_range(first_c, last_c, ordered_cols)
            if not cols:
                continue
            align: str | None = None
            anchor: str = cols[0]
            down: list[str] = []
            rest = toks[3:]
            i = 0
            while i < len(rest):
                tok = rest[i]
                if tok.lower() == "through" and i + 1 < len(rest):
                    last_r = rest[i + 1]
                    if ordered_rows:
                        if last_r in ordered_rows:
                            ri = ordered_rows.index(rid)
                            rj = ordered_rows.index(last_r)
                            if rj > ri:
                                down = ordered_rows[ri + 1 : rj + 1]
                    else:
                        seq = _expand_seq_range(rid, last_r, None)
                        if len(seq) >= 2 and seq[0] == rid:
                            down = seq[1:]
                        elif last_r != rid:
                            down = [last_r]
                    i += 2
                    continue
                if tok.startswith("@") and len(tok) > 1:
                    cand = tok[1:]
                    if cand in cols:
                        anchor = cand
                elif tok.lower() in _ALIGN_ALIAS:
                    align = _ALIGN_ALIAS[tok.lower()]
                i += 1
            sp_entry: dict[str, Any] = {
                "cols": cols,
                "anchor": anchor,
                "align": align,
            }
            if down:
                sp_entry["down"] = down
            spans_out.setdefault(rid, []).append(sp_entry)

    return {
        "header": header_out,
        "roles": roles_out,
        "spans": spans_out,
    }


STRUCTURE_PROMPT = (
    "Extract the printed table structure (multi-row headers, row roles, and cell/brace spans) for the given table image and grid.\n"
    "Rules:\n"
    "- Multi-row headers: '^top[-bottom] printed text = first_col[..last_col]' (line 1 at top; include printed units).\n"
    "- Non-data row roles: 'role rNNN section|item|subtotal|total|carried|mean|note|units|head [wide]' ('wide' when label spans across the table).\n"
    "- Spans/braces: 'span rNNN first_col[..last_col] [centre|left|right] [@anchor_col] [through rMMM]' for a single value printed across columns or braced down rows.\n"
    "- Use ONLY the column ids and row ids listed below. Preserve exact printed header spelling, accents, and footnote keys."
)
