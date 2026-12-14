"""Comprehensive tests for DigaVLM v3 multi-task formats (Task E blocks, Task F structure) and dataset harvesting."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import random

import pymupdf
import pytest

from diga import blocks as diga_blocks
from diga import element as diga_element
from diga import lib as diga_lib
from diga import pin as diga_pin
from diga import structure as diga_structure
from diga.models.dataset import (
    _extract_element_record,
    _extract_page_blocks_records,
    _process_book_cells,
    _process_book_structure,
    _process_book_vlm,
    _resolve_vlm_out_dir,
    _select_blocks_records,
    accepted_pages,
    build_cli_parser,
    build_vlm_dataset,
    resolve_splits,
)
from diga.models.format import (
    BLOCKS_PROMPT,
    STRUCTURE_PROMPT,
    blocks_to_diga_got,
    build_structure_prompt,
    encode_blocks,
    encode_structure,
    parse_blocks,
    parse_structure,
)


# ---------------------------------------------------------------------------
# 1. Task E (blocks): encode_blocks / parse_blocks / blocks_to_diga_got
# ---------------------------------------------------------------------------


def test_encode_and_parse_blocks_full_roundtrip_math_groups_figures_and_pictures():
    payload = {
        "blocks": [
            {
                "role": "running-head",
                "marked": "[FUNCTIONS OF SEVERAL ANGLES.]{.smallcaps}",
                "text": "FUNCTIONS OF SEVERAL ANGLES.",
                "box": [240.2, 55.8, 760.4, 72.1],
                "group": [],
            },
            {
                "role": "page-number",
                "text": "65",
                "box": [900, 56, 924, 72],
                "group": [],
            },
            {
                "role": "heading",
                "marked": "**MINISTERIO DE AGRICULTURA**\n\nSERVICIO DE ESTADISTICA",
                "box": [80, 90, 910, 145],
                "group": [
                    {"label": "table 35 with its title", "box": [48, 85, 950, 620]},
                    {"label": "title of table 35", "box": [78, 85, 912, 150]},
                ],
            },
            {
                "role": "example",
                "marked": r"4. If $\tan\alpha = \frac{3}{4}$ and $\nu \neq \nabla |x|$, compute $\sin(\alpha + \beta)$.",
                "box": [120, 160, 880, 195],
                "group": [
                    {"label": "table 35 with its title", "box": [48, 85, 950, 620]},
                ],
            },
            {
                "role": "display",
                "marked": r"$$AB^2 + OA^2 = OB^2, \quad \mathrm{or} \quad \sin^2 x + \cos^2 x = 1. \tag{3}$$",
                "box": [266, 205, 745, 232],
                "group": [
                    {"label": "table 35 with its title", "box": [48, 85, 950, 620]},
                ],
            },
            {
                "role": "paragraph",
                "marked": "Seal ▣ printed beside | pipe | text and trailing backslash \\.",
                "box": [87, 245, 920, 290],
                "group": [
                    {"label": "table 35 with its title", "box": [48, 85, 950, 620]},
                ],
                "pictures": [
                    {"box": [150, 248, 190, 275], "shows": "official stamp"},
                    {"box": [400, 250, 430, 280], "shows": None},
                ],
            },
            {
                "role": "table",
                "text": "▦",
                "box": [50, 300, 945, 580],
                "part": "t35",
                "group": [
                    {"label": "table 35 with its title", "box": [48, 85, 950, 620]},
                ],
            },
            {
                "role": "footnote",
                "marked": "1) See *Note* on p. 42.",
                "box": [50, 590, 650, 615],
                "group": [
                    {"label": "table 35 with its title", "box": [48, 85, 950, 620]},
                ],
            },
            {
                "role": "signature",
                "marked": "[CROCK. TRIG.]{.smallcaps} — 5",
                "box": [410, 930, 590, 950],
                "group": [],
            },
        ],
        "figures": [
            {
                "number": "41",
                "box": [539, 169, 916, 370],
                "caption": "Fig. 41.",
                "caption_box": [702, 345, 766, 354],
                "shows": "A right triangle diagram with lines of sight from A to B and C.",
                "labels": [
                    {"text": "A", "box": [622, 271, 628, 279]},
                    {"text": r"$\alpha$", "box": None},
                    {"text": r"$\beta$", "box": None},
                ],
            },
            {
                "number": None,
                "box": [18, 65, 964, 906],
                "caption": "SUPERFICIE TOTAL SEMBRADA\nEN EL AÑO 1942-43",
                "caption_box": [597, 83, 943, 143],
                "shows": "Choropleth map of provinces.",
                "labels": [],
            },
        ],
        "notes": "Bottom margin slightly cropped.\nLine two of note.",
    }

    encoded = encode_blocks(payload)
    # Single-backslash LaTeX preserved natively (no doubled \\frac or mangled \nu)
    assert r"\frac{3}{4}" in encoded
    assert r"\nu \neq \nabla |x|" in encoded
    assert r"\\frac" not in encoded
    assert "[FUNCTIONS OF SEVERAL ANGLES.]{.smallcaps}" in encoded
    assert "▣" in encoded
    assert "▦" in encoded
    assert "G [48,85,950,620] | table 35 with its title" in encoded
    assert "FIG 41 [539,169,916,370]" in encoded
    assert "FIG [18,65,964,906]" in encoded

    parsed = parse_blocks(encoded)
    assert len(parsed["blocks"]) == len(payload["blocks"])
    assert parsed["blocks"][0] == {
        "role": "running-head",
        "text": "[FUNCTIONS OF SEVERAL ANGLES.]{.smallcaps}",
        "box": [240, 56, 760, 72],
        "group": [],
    }
    assert parsed["blocks"][2]["text"] == "**MINISTERIO DE AGRICULTURA**\n\nSERVICIO DE ESTADISTICA"
    assert [g["label"] for g in parsed["blocks"][2]["group"]] == [
        "table 35 with its title",
        "title of table 35",
    ]
    assert parsed["blocks"][3]["text"] == r"4. If $\tan\alpha = \frac{3}{4}$ and $\nu \neq \nabla |x|$, compute $\sin(\alpha + \beta)$."
    assert parsed["blocks"][4]["role"] == "display"
    assert parsed["blocks"][4]["text"] == r"$$AB^2 + OA^2 = OB^2, \quad \mathrm{or} \quad \sin^2 x + \cos^2 x = 1. \tag{3}$$"
    assert parsed["blocks"][5]["text"] == "Seal ▣ printed beside | pipe | text and trailing backslash \\."
    assert parsed["blocks"][5]["pictures"] == [
        {"box": [150, 248, 190, 275], "shows": "official stamp"},
        {"box": [400, 250, 430, 280], "shows": None},
    ]
    assert parsed["blocks"][6]["role"] == "table"
    assert parsed["blocks"][6]["text"] == "▦"
    assert parsed["blocks"][6]["part"] == "t35"
    assert parsed["blocks"][8]["group"] == []

    # Group membership tracking
    assert len(parsed["groups"]) == 2
    assert parsed["groups"][0]["label"] == "table 35 with its title"
    assert parsed["groups"][0]["depth"] == 0
    assert parsed["groups"][0]["blocks"] == [2, 3, 4, 5, 6, 7]
    assert parsed["groups"][1]["label"] == "title of table 35"
    assert parsed["groups"][1]["depth"] == 1
    assert parsed["groups"][1]["blocks"] == [2]

    # Figures round-trip losslessly
    assert len(parsed["figures"]) == 2
    assert parsed["figures"][0] == payload["figures"][0]
    assert parsed["figures"][1] == payload["figures"][1]
    assert parsed["notes"] == "Bottom margin slightly cropped.\nLine two of note."

    # Idempotent second round-trip
    assert encode_blocks(parsed) == encoded

    # Direct interoperability with production diga.blocks.parse()
    got = blocks_to_diga_got(parsed)
    d_blocks, d_figs = diga_blocks.parse(got)
    assert any(b["role"] == "display" and r"\tag{3}" in b["marked"] for b in d_blocks)
    assert any(b["role"] == "table" and b.get("said_part") == "t35" for b in d_blocks)
    assert any(b.get("pictures") and len(b["pictures"]) == 2 for b in d_blocks)
    assert len(d_figs) == 2
    assert d_figs[0]["number"] == "41"
    assert d_figs[0]["box"] == [539.0, 169.0, 916.0, 370.0]
    assert [lb["marked"] for lb in d_figs[0]["labels"]] == ["A", r"$\alpha$", r"$\beta$"]


def test_encode_blocks_accepts_nested_group_tree_and_handles_edge_cases():
    nested = {
        "blocks": [
            {
                "role": "group",
                "label": "left column",
                "box": [20, 80, 490, 920],
                "blocks": [
                    {"kind": "heading", "text": "CROPS", "box": [180, 90, 320, 110]},
                    {"kind": "paragraph", "text": "Wheat output rose.", "box": [25, 120, 485, 160]},
                ],
            },
            {
                "role": "group",
                "label": "right column",
                "box": [510, 80, 980, 920],
                "blocks": [
                    {"role": "table", "text": "▦", "box": [515, 100, 975, 500]},
                ],
            },
        ]
    }
    encoded = encode_blocks(nested)
    parsed = parse_blocks(encoded)
    assert len(parsed["blocks"]) == 3
    assert parsed["blocks"][0]["group"] == [{"label": "left column", "box": [20, 80, 490, 920]}]
    assert parsed["blocks"][2]["group"] == [{"label": "right column", "box": [510, 80, 980, 920]}]

    # Unclosed /G, unclosed /FIG, fenced output, and degenerate boxes never raise
    noisy = "\n".join(
        [
            "```blocks",
            "G | unboxed group",
            "B equation [500,500,400,400] | $$x = 1$$",
            "FIG 7 [10,20,300,200]",
            "LBL | P",
            "```",
        ]
    )
    p = parse_blocks(noisy)
    assert len(p["blocks"]) == 1
    assert p["blocks"][0]["role"] == "display"
    assert p["blocks"][0]["box"] is None
    assert p["blocks"][0]["group"] == [{"label": "unboxed group", "box": None}]
    assert len(p["figures"]) == 1
    assert p["figures"][0]["number"] == "7"
    assert p["figures"][0]["labels"] == [{"text": "P", "box": None}]
    assert parse_blocks("") == {"blocks": [], "groups": [], "figures": [], "notes": ""}
    assert "G [x0,y0,x1,y1]" in BLOCKS_PROMPT


# ---------------------------------------------------------------------------
# 2. Task F (structure): encode_structure / parse_structure / build_structure_prompt
# ---------------------------------------------------------------------------


def test_encode_and_parse_structure_roundtrip_and_diga_structure_compatibility():
    cols = [
        {"id": "designation", "name": "DÉSIGNATION"},
        {"id": "unites", "name": "UNITÉS"},
        {"id": "cg_brut", "name": "Quantités au brut"},
        {"id": "cg_net", "name": "Quantités au net"},
        {"id": "cg_val", "name": "Valeurs"},
        {"id": "idx_1935", "name": "Indice"},
    ]
    rows_dict = {
        "r001": {"designation": "ANIMAUX VIVANTS.", "unites": "", "cg_brut": "", "cg_net": "", "cg_val": "", "idx_1935": ""},
        "r002": {"designation": "Chevaux", "unites": "Têtes", "cg_brut": "1 200", "cg_net": "", "cg_val": "4 500", "idx_1935": "105"},
        "r003": {"designation": "", "unites": "", "cg_brut": "800", "cg_net": "750", "cg_val": "3 000", "idx_1935": "98"},
        "r004": {"designation": "", "unites": "", "cg_brut": "500", "cg_net": "480", "cg_val": "1 900", "idx_1935": "102"},
        "r005": {"designation": "Sous-total", "unites": "", "cg_brut": "2 500", "cg_net": "", "cg_val": "9 400", "idx_1935": ""},
        "r006": {"designation": "Report", "unites": "", "cg_brut": "100", "cg_net": "95", "cg_val": "400", "idx_1935": ""},
        "r007": {"designation": "Total général", "unites": "", "cg_brut": "", "cg_net": "2 600", "cg_val": "9 800", "idx_1935": "101"},
        "r008": {"designation": "Nota: chiffres provisoires.", "unites": "", "cg_brut": "", "cg_net": "", "cg_val": "", "idx_1935": ""},
    }
    st = {
        "columns": cols,
        "rows": rows_dict,
        "header": [
            {"text": "DÉSIGNATION DES MARCHANDISES.", "cols": ["designation"], "levels": [1, 3]},
            {"text": "UNITÉS.", "cols": ["unites"], "levels": [1, 3]},
            {"text": "COMMERCE GÉNÉRAL.", "cols": ["cg_brut", "cg_net", "cg_val"], "levels": [1, 1]},
            {"text": "Quantités.", "cols": ["cg_brut", "cg_net"], "levels": [2, 2]},
            {"text": "au brut", "cols": ["cg_brut"], "levels": [3, 3]},
            {"text": "au net", "cols": ["cg_net"], "levels": [3, 3]},
            {"text": "Valeurs.", "cols": ["cg_val"], "levels": [2, 2]},
            {"text": "mille fr.", "cols": ["cg_val"], "levels": [3, 3]},
            {"text": "1931-35 = 100", "cols": ["idx_1935"], "levels": [1, 3]},
        ],
        "roles": {
            "r001": {"role": "section", "wide": True, "from": "event"},
            "r005": {"role": "subtotal", "wide": False, "from": "event"},
            "r006": {"role": "carried", "wide": False, "from": "event"},
            "r007": {"role": "total", "wide": False, "from": "event"},
            "r008": {"role": "note", "wide": True, "from": "event"},
        },
        "spans": {
            "r002": [
                {"cols": ["designation"], "anchor": "designation", "align": "centre", "down": ["r003", "r004"]},
                {"cols": ["unites"], "anchor": "unites", "align": "centre", "down": ["r003", "r004"]},
                {"cols": ["cg_brut", "cg_net"], "anchor": "cg_brut", "align": "centre"},
            ],
            "r005": [
                {"cols": ["cg_brut", "cg_net"], "anchor": "cg_brut", "align": None},
            ],
            "r007": [
                {"cols": ["cg_brut", "cg_net"], "anchor": "cg_net", "align": "right"},
            ],
        },
    }

    encoded = encode_structure(st)
    assert "^1-3 DÉSIGNATION DES MARCHANDISES. = designation" in encoded
    assert "^1 COMMERCE GÉNÉRAL. = cg_brut..cg_val" in encoded
    assert "^1-3 1931-35 = 100 = idx_1935" in encoded
    assert "role r001 section wide" in encoded
    assert "role r007 total" in encoded
    assert "span r002 designation centre through r004" in encoded
    assert "span r005 cg_brut..cg_net" in encoded
    assert "span r007 cg_brut..cg_net right @cg_net" in encoded

    # Round-trip through format.parse_structure with explicit columns and row_ids
    col_ids = [c["id"] for c in cols]
    row_ids = list(rows_dict.keys())
    parsed = parse_structure(encoded, columns=col_ids, row_ids=row_ids)
    assert parsed["header"] == sorted(
        st["header"],
        key=lambda h: (h["levels"][0], col_ids.index(h["cols"][0]), h["levels"][1], len(h["cols"]), h["text"]),
    )
    assert parsed["roles"] == {
        "r001": {"role": "section", "wide": True},
        "r005": {"role": "subtotal", "wide": False},
        "r006": {"role": "carried", "wide": False},
        "r007": {"role": "total", "wide": False},
        "r008": {"role": "note", "wide": True},
    }
    assert parsed["spans"] == st["spans"]
    assert encode_structure(parsed, columns=col_ids, row_ids=row_ids) == encoded

    # Direct compatibility with production diga.structure.parse_structure(text, st)
    prod_parsed = diga_structure.parse_structure(encoded, st)
    assert len(prod_parsed["header"]) == len(st["header"])
    assert any(h["text"] == "1931-35 = 100" and h["cols"] == ["idx_1935"] for h in prod_parsed["header"])
    assert len(prod_parsed["roles"]) == 5
    assert len(prod_parsed["spans"]) == 5

    # Prompt context preserves exact column ids, row ids, and empty cells for brace/span detection
    prompt = build_structure_prompt(cols, rows_dict)
    assert prompt.startswith(STRUCTURE_PROMPT)
    assert "COLUMNS: designation | unites | cg_brut | cg_net | cg_val | idx_1935" in prompt
    assert "r003 |  |  | 800 | 750 | 3 000 | 98" in prompt


def test_parse_structure_without_schema_and_pin_header_fallback():
    raw = "\n".join(
        [
            "```",
            "# comment line",
            "^1 GROUP = c01..c03  # inline comment",
            "^2 A = c01",
            "role r001 section wide",
            "span r002 c01 centre through r005",
            "```",
        ]
    )
    parsed = parse_structure(raw)
    assert parsed["header"][0] == {"text": "GROUP", "cols": ["c01", "c02", "c03"], "levels": [1, 1]}
    assert parsed["roles"] == {"r001": {"role": "section", "wide": True}}
    assert parsed["spans"] == {
        "r002": [{"cols": ["c01"], "anchor": "c01", "align": "centre", "down": ["r003", "r004", "r005"]}]
    }

    # pin_or_header_info supplies header/columns when state omits them
    enc = encode_structure(
        {"roles": {"r002": "total"}, "spans": {}},
        {"columns": ["label", "c01"], "header": [{"text": "Year", "cols": ["c01"], "levels": [1, 1]}]},
    )
    assert "^1 Year = c01" in enc
    assert "role r002 total" in enc


# ---------------------------------------------------------------------------
# 3. Synthetic library helpers for acceptance filter & v3 harvesting tests
# ---------------------------------------------------------------------------


def _make_book(
    lib_root: Path,
    slug: str,
    *,
    pdf_pages: int = 4,
    harness_toml: str | None = None,
    harness_log: list[dict] | None = None,
) -> Path:
    sdir = lib_root / "sources" / slug
    sdir.mkdir(parents=True, exist_ok=True)
    blobs = lib_root / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for p_i in range(pdf_pages):
        pg = doc.new_page(width=420, height=560)
        pg.insert_text((36, 40), f"{slug}  PAGE {p_i + 1}")
        pg.insert_text((36, 110), f"Header Col1 Col2  p{p_i + 1}")
        pg.insert_text((36, 170), f"France  1 234  56.7")
        pg.insert_text((36, 220), f"Total  1 234  56.7")
    pdf_bytes = doc.tobytes()
    doc.close()
    sha = hashlib.sha256(pdf_bytes).hexdigest()
    (blobs / f"{sha}.pdf").write_bytes(pdf_bytes)
    (sdir / "source.json").write_text(
        json.dumps({"slug": slug, "sha256": sha, "pdf_pages": pdf_pages}),
        encoding="utf-8",
    )
    if harness_toml is not None:
        (sdir / "harness.toml").write_text(harness_toml, encoding="utf-8")
    if harness_log is not None:
        (sdir / "harness-log.jsonl").write_text(
            "\n".join(json.dumps(e) for e in harness_log) + "\n",
            encoding="utf-8",
        )
    return sdir


def _add_table(
    lib_root: Path,
    slug: str,
    page: int,
    el_name: str,
    *,
    cols: list[dict] | None = None,
    rows: list[dict] | None = None,
    header: list[dict] | None = None,
    roles: dict[str, tuple[str, bool]] | None = None,
    spans: list[tuple[str, list[str], str | None, str | None, list[str]]] | None = None,
    retire: bool = False,
    open_issue_decided: bool = False,
    open_issue_undecided: bool = False,
    reader: str = "test",
) -> diga_element.Element:
    cols = cols or [
        {"id": "label", "name": "Pays"},
        {"id": "c01", "name": "1934"},
        {"id": "c02", "name": "1935"},
    ]
    rows = rows or [
        {"id": "r001", "cells": {"label": "EUROPE", "c01": "", "c02": ""}},
        {"id": "r002", "cells": {"label": "France", "c01": "1 234", "c02": ""}},
        {"id": "r003", "cells": {"label": "Espagne", "c01": "456", "c02": "789"}},
        {"id": "r004", "cells": {"label": "Total", "c01": "1 690", "c02": "789"}},
    ]
    el = diga_element.Element(diga_lib.Ref(slug, page, el_name))
    el.add_reading("table", cols, rows, {"reader": reader}, by="test")
    for idx, r in enumerate(rows):
        y0 = 140.0 + idx * 55.0
        for ci, c in enumerate(cols):
            x0 = 40.0 + ci * 220.0
            diga_pin.set_agent_box(el, r["id"], c["id"], [x0, y0, x0 + 180.0, y0 + 35.0], by="test", src="agent")
    if header:
        el.set_header(header, by="test", reason="printed header")
    for rid, (rname, wide) in (roles or {}).items():
        el.set_role(rid, rname, by="test", wide=wide)
    for rid, scols, align, anchor, down in spans or []:
        el.set_span(rid, scols, by="test", align=align, anchor=anchor, down=down or None, seen="span")
    if open_issue_decided:
        iss = el.issue("r004", "c01", "print misprint in total", by="test")
        el.decide(
            iss["id"],
            "verified print misprint on scan",
            by="test",
            use="1 690",
            why=["print-error"],
            evidence=["close-look"],
        )
    if open_issue_undecided:
        el.issue("r002", "c01", "unverified smudge", by="test")
    if retire:
        el._append("retire", "test", reason="superseded")
    return el


def _add_blocks_element(
    lib_root: Path,
    slug: str,
    page: int,
    el_name: str,
    rows: list[dict],
    *,
    box: list[float] | None = None,
    open_issue_undecided: bool = False,
) -> diga_element.Element:
    from diga import markup as diga_markup

    norm_rows: list[dict] = []
    for r in rows:
        nr = dict(r)
        mk = (nr.get("marked") or {}).get("text") if isinstance(nr.get("marked"), dict) else None
        if mk:
            nr["cells"] = {"text": diga_markup.plain(mk)}
        norm_rows.append(nr)
    el = diga_element.Element(diga_lib.Ref(slug, page, el_name))
    cols = [{"id": "text", "name": "text"}]
    method = {"reader": "test", "blocks": True, "blocks_version": "blocks-6"}
    el.add_reading("text", cols, norm_rows, method, by="test", box=box)
    if open_issue_undecided:
        el.issue("b001", "text", "unresolved block doubt", by="test")
    return el


def _add_figure_element(
    lib_root: Path,
    slug: str,
    page: int,
    el_name: str,
    *,
    number: str | None = "41",
    caption: str | None = "Fig. 41.",
    shows: str = "Geometric diagram.",
    box: list[float] | None = None,
    labels: list[tuple[str, list[float] | None]] | None = None,
) -> diga_element.Element:
    el = diga_element.Element(diga_lib.Ref(slug, page, el_name))
    cols = [{"id": "text", "name": "text"}]
    fbox = box or [540.0, 170.0, 910.0, 370.0]
    rows: list[dict] = []
    if caption:
        rows.append({"id": "r001", "cells": {"text": caption}, "role": "caption", "box": [700.0, 345.0, 770.0, 355.0]})
    for i, (ltxt, lbox) in enumerate(labels or [], start=len(rows) + 1):
        r: dict = {"id": f"r{i:03d}", "cells": {"text": ltxt}, "role": "label"}
        if ltxt.startswith("$") and ltxt.endswith("$"):
            r["cells"]["text"] = ltxt.strip("$")
            r["marked"] = {"text": ltxt}
        if lbox is not None:
            r["box"] = lbox
        rows.append(r)
    info = {
        "number": number,
        "caption": caption,
        "shows": shows,
        "box": fbox,
        "box_how": "layout",
    }
    el.add_reading(
        "figure",
        cols,
        rows,
        {"reader": "test", "blocks": True, "figure_of": f"{slug}/p{page}/text"},
        by="test",
        box=fbox,
        extra={"figure": info},
    )
    return el


# ---------------------------------------------------------------------------
# 4. Acceptance filter: n_undecided == 0, done units, hygiene exclusions
# ---------------------------------------------------------------------------


def test_acceptance_filter_n_undecided_and_done_unit_pages(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path))
    slug = "accept-test-book"
    htoml = (
        f'[book]\nslug = "{slug}"\n'
        '[[unit]]\nid = "u1"\npages = [1]\n'
        '[[unit]]\nid = "u2"\npages = [2]\n'
        '[[unit]]\nid = "u3"\npages = [3]\n'
    )
    hlog = [
        {"event": "done", "unit": "u1", "by": "agent"},
        {"event": "done", "unit": "u2", "by": "agent"},
        {"event": "rejected", "unit": "u2", "why": "rework"},
        {"event": "claimed", "unit": "u3", "by": "agent"},
    ]
    _make_book(tmp_path, slug, pdf_pages=3, harness_toml=htoml, harness_log=hlog)

    # Only page 1 is accepted (u1 done; u2 rejected; u3 only claimed)
    assert accepted_pages(tmp_path, slug) == {1}

    hdr = [
        {"text": "Pays", "cols": ["label"], "levels": [1, 1]},
        {"text": "1934", "cols": ["c01"], "levels": [1, 1]},
        {"text": "1935", "cols": ["c02"], "levels": [1, 1]},
    ]
    # Page 1: verified print misprint (open issue WITH decision -> n_open==1, n_undecided==0) -> INCLUDED
    _add_table(tmp_path, slug, 1, "t_misprint", header=hdr, open_issue_decided=True)
    # Page 1: undecided open issue (n_undecided==1) -> EXCLUDED
    _add_table(tmp_path, slug, 1, "t_undecided", header=hdr, open_issue_undecided=True)
    # Page 1: retired -> EXCLUDED
    _add_table(tmp_path, slug, 1, "t_retired", header=hdr, retire=True)
    # Page 1: working copy -> EXCLUDED
    _add_table(tmp_path, slug, 1, "raw_t01", header=hdr)
    # Page 1: rough OCR layer -> EXCLUDED
    rough = diga_element.Element(diga_lib.Ref(slug, 1, "ocr_rough"))
    rough.add_reading(
        "text",
        [{"id": "text", "name": "text"}],
        [{"id": "r001", "cells": {"text": "rough ocr line"}}],
        {"reader": "ocr"},
        by="test",
    )
    # Page 2 (rejected unit) & Page 3 (claimed unit): clean tables -> MUST BE EXCLUDED by accepted_pages
    _add_table(tmp_path, slug, 2, "t_rejected_unit", header=hdr)
    _add_table(tmp_path, slug, 3, "t_claimed_unit", header=hdr)

    rec_mis = _extract_element_record(tmp_path, slug, 1, "t_misprint")
    assert rec_mis is not None
    assert rec_mis["n_open"] == 1
    assert rec_mis["n_undecided"] == 0

    rec_undec = _extract_element_record(tmp_path, slug, 1, "t_undecided")
    assert rec_undec is not None
    assert rec_undec["n_undecided"] == 1

    assert _extract_element_record(tmp_path, slug, 1, "t_retired") is None
    assert _extract_element_record(tmp_path, slug, 1, "raw_t01") is None
    assert _extract_element_record(tmp_path, slug, 1, "ocr_rough") is None

    # Cell crops harvester includes t_misprint and excludes undecided/retired/working_copy/non-done pages
    cell_recs = _process_book_cells((str(tmp_path), slug, str(tmp_path / "cells"), 100, 150, 7, True))
    assert cell_recs
    assert {(r["page"], r["element"]) for r in cell_recs} == {(1, "t_misprint")}

    # VLM table harvester includes t_misprint and excludes everything else
    vlm_recs = _process_book_vlm((str(tmp_path), slug, str(tmp_path / "vlm"), 50, 10, [], 11))
    assert vlm_recs
    assert {(r["page"], r["element"]) for r in vlm_recs} == {(1, "t_misprint")}

    # Task F structure harvester includes t_misprint and excludes everything else
    str_recs = _process_book_structure((str(tmp_path), slug, str(tmp_path / "struct"), 50, [], 19, True, 2))
    assert str_recs
    assert {(r["page"], r["element"]) for r in str_recs} == {(1, "t_misprint")}


# ---------------------------------------------------------------------------
# 5. Task E & Task F dataset harvesting: downsampling, upsampling, zero-leak
# ---------------------------------------------------------------------------


def test_vlm_v3_harvest_blocks_downsampling_upsampling_and_no_val_test_upsampling(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path))
    splits_toml = tmp_path / "splits.toml"
    splits_toml.write_text(
        'locked_test = ["book-test"]\n'
        'locked_val = ["book-val"]\n'
        'pre_harness_allow = ["book-train-a", "book-train-b", "book-val", "book-test"]\n'
        "[edition_groups]\n",
        encoding="utf-8",
    )

    # Train book A: 1 display-math page, 1 figure page, 3 pure part-pointer pages, 1 spans table, 1 plain table
    _make_book(tmp_path, "book-train-a", pdf_pages=5)
    # p1: display math direct blocks
    _add_blocks_element(
        tmp_path,
        "book-train-a",
        1,
        "text",
        [
            {"id": "b001", "cells": {"text": "FUNCTIONS."}, "marked": {"text": "[FUNCTIONS.]{.smallcaps}"}, "role": "running-head", "box": [300.0, 50.0, 700.0, 70.0]},
            {"id": "b002", "cells": {"text": "sin^2 x + cos^2 x = 1"}, "marked": {"text": r"$$\sin^2 x + \cos^2 x = 1. \tag{1}$$"}, "role": "display", "box": [200.0, 150.0, 800.0, 185.0]},
        ],
    )
    # p2: direct block + standalone figure
    _add_blocks_element(
        tmp_path,
        "book-train-a",
        2,
        "text",
        [
            {"id": "b001", "cells": {"text": "See Fig. 41."}, "role": "paragraph", "box": [60.0, 100.0, 480.0, 140.0]},
            {"id": "b002", "cells": {"text": "▦"}, "role": "figure", "part": "book-train-a/p2/fig41", "box": [540.0, 170.0, 910.0, 370.0]},
        ],
    )
    _add_figure_element(tmp_path, "book-train-a", 2, "fig41", labels=[("A", [620.0, 270.0, 635.0, 285.0]), (r"$\alpha$", None)])

    # p3, p4, p5: pure part-pointer pages (head + table) + tables with/without spans
    hdr = [
        {"text": "Pays", "cols": ["label"], "levels": [1, 2]},
        {"text": "VALEURS", "cols": ["c01", "c02"], "levels": [1, 1]},
        {"text": "1934", "cols": ["c01"], "levels": [2, 2]},
        {"text": "1935", "cols": ["c02"], "levels": [2, 2]},
    ]
    for pnum in (3, 4, 5):
        head_el = diga_element.Element(diga_lib.Ref("book-train-a", pnum, "head"))
        head_el.add_reading(
            "text",
            [{"id": "text", "name": "text"}],
            [{"id": "r001", "cells": {"text": f"TABLEAU {pnum}"}, "box": [200.0, 40.0, 600.0, 70.0]}],
            {"reader": "test"},
            by="test",
        )
        spans = [("r002", ["c01", "c02"], "centre", "c01", [])] if pnum == 3 else []
        _add_table(
            tmp_path,
            "book-train-a",
            pnum,
            "t01",
            header=hdr,
            roles={"r001": ("section", True), "r004": ("total", False)},
            spans=spans,
            open_issue_decided=(pnum == 3),
        )
        _add_blocks_element(
            tmp_path,
            "book-train-a",
            pnum,
            "text",
            [
                {"id": "b001", "cells": {"text": "▦"}, "role": "heading", "part": f"book-train-a/p{pnum}/head", "part_rows": ["r001"], "box": [200.0, 40.0, 600.0, 70.0]},
                {"id": "b002", "cells": {"text": "▦"}, "role": "table", "part": f"book-train-a/p{pnum}/t01", "box": [50.0, 130.0, 700.0, 360.0]},
            ],
        )

    # Train book B: 3 pure part-pointer pages (tests stratified round-robin cap across train books)
    _make_book(tmp_path, "book-train-b", pdf_pages=3)
    for pnum in (1, 2, 3):
        _add_table(tmp_path, "book-train-b", pnum, "t01", header=hdr, roles={"r004": ("total", False)})
        _add_blocks_element(
            tmp_path,
            "book-train-b",
            pnum,
            "text",
            [
                {"id": "b001", "cells": {"text": "▦"}, "role": "table", "part": f"book-train-b/p{pnum}/t01", "box": [50.0, 130.0, 700.0, 360.0]},
            ],
        )

    # Val & Test books: each has 1 display-math + figure page AND 1 spans table (MUST NEVER upsample!)
    for slug in ("book-val", "book-test"):
        _make_book(tmp_path, slug, pdf_pages=2)
        _add_blocks_element(
            tmp_path,
            slug,
            1,
            "text",
            [
                {"id": "b001", "cells": {"text": "x^2 = 4"}, "marked": {"text": "$$x^2 = 4$$"}, "role": "display", "box": [200.0, 120.0, 600.0, 160.0]},
            ],
        )
        _add_figure_element(tmp_path, slug, 1, "fig1")
        _add_table(
            tmp_path,
            slug,
            2,
            "t01",
            header=hdr,
            roles={"r004": ("total", False)},
            spans=[("r002", ["c01", "c02"], "centre", "c01", [])],
        )

    out_dir = tmp_path / "v3_out"
    summary = build_vlm_dataset(
        tmp_path,
        out_dir,
        workers=1,
        include_v3_tasks=True,
        tasks={"blocks", "structure"},
        max_pure_part_blocks=2,
        figure_upsample=4,
        display_math_upsample=8,
        spans_upsample=2,
        include_test=True,
        splits_path=splits_toml,
    )
    assert summary["train"] > 0 and summary["val"] > 0 and summary["test"] > 0

    def _read_manifest(split: str) -> list[dict]:
        return [json.loads(ln) for ln in (out_dir / split / "manifest.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]

    tr = _read_manifest("train")
    va = _read_manifest("val")
    te = _read_manifest("test")

    # Strict zero split leakage
    tr_slugs = {e["slug"] for e in tr}
    va_slugs = {e["slug"] for e in va}
    te_slugs = {e["slug"] for e in te}
    assert tr_slugs == {"book-train-a", "book-train-b"}
    assert va_slugs == {"book-val"}
    assert te_slugs == {"book-test"}
    assert tr_slugs.isdisjoint(va_slugs) and tr_slugs.isdisjoint(te_slugs) and va_slugs.isdisjoint(te_slugs)

    # Task E (blocks) checks in train:
    tr_blk = [e for e in tr if e["task"] == "blocks"]
    # Display-math page upsampled 8x, preserving exact $$...$$ and smallcaps
    tr_math = [e for e in tr_blk if e["has_display_math"]]
    assert len(tr_math) == 8
    assert all(r"$$\sin^2 x + \cos^2 x = 1. \tag{1}$$" in e["target"] for e in tr_math)
    assert all("[FUNCTIONS.]{.smallcaps}" in e["target"] for e in tr_math)
    # Figure page upsampled 4x, containing native FIG block (and no redundant ▦ figure stub)
    tr_fig = [e for e in tr_blk if e["has_figures"]]
    assert len(tr_fig) == 4
    for e in tr_fig:
        p = parse_blocks(e["target"])
        assert len(p["figures"]) == 1
        assert p["figures"][0]["number"] == "41"
        assert all(b["role"] != "figure" for b in p["blocks"])
    # Pure part-pointer builds stratified-downsampled to exact cap=2 (1 from book-train-a, 1 from book-train-b)
    tr_pure = [e for e in tr_blk if e["is_pure_part_build"]]
    assert len(tr_pure) == 2
    assert {e["slug"] for e in tr_pure} == {"book-train-a", "book-train-b"}
    # Resolved head part pointer carries real text "TABLEAU N" (not ▦) while table carries ▦
    pure_a = next(e for e in tr_pure if e["slug"] == "book-train-a")
    parsed_pure_a = parse_blocks(pure_a["target"])
    assert any(b["role"] == "heading" and b["text"].startswith("TABLEAU ") for b in parsed_pure_a["blocks"])
    assert any(b["role"] == "table" and b["text"] == "▦" and b["box"] is not None for b in parsed_pure_a["blocks"])

    # Task F (structure) checks in train: spans table (with decided print misprint!) upsampled 2x, non-spans 1x
    tr_str = [e for e in tr if e["task"] == "structure"]
    tr_str_spans = [e for e in tr_str if e["has_spans"]]
    tr_str_plain = [e for e in tr_str if not e["has_spans"]]
    assert len(tr_str_spans) == 2
    assert len(tr_str_plain) == 5  # 2 plain from book-train-a + 3 plain from book-train-b
    for e in tr_str_spans:
        ps = parse_structure(e["target"], columns=["label", "c01", "c02"], row_ids=["r001", "r002", "r003", "r004"])
        assert ps["spans"]["r002"][0]["cols"] == ["c01", "c02"]
        assert ps["roles"]["r001"] == {"role": "section", "wide": True}
        assert len(ps["header"]) == 4

    # Val and Test MUST NEVER be upsampled (exact 1 clean copy per blocks page and 1 clean copy per spans table)
    for split_recs in (va, te):
        s_blk = [e for e in split_recs if e["task"] == "blocks"]
        s_str = [e for e in split_recs if e["task"] == "structure"]
        assert len(s_blk) == 1
        assert s_blk[0]["severity"] == "clean"
        assert len(s_str) == 1
        assert s_str[0]["severity"] == "clean"
        assert s_str[0]["has_spans"] is True


def test_select_blocks_records_determinism_and_cli_flags():
    recs_by_slug = {
        "b1": [{"page": i, "element": "text", "is_pure_part_build": True} for i in range(1, 6)],
        "b2": [
            {"page": 1, "element": "text", "is_pure_part_build": False},
            *[{"page": i, "element": "text", "is_pure_part_build": True} for i in range(2, 7)],
        ],
    }
    s1 = _select_blocks_records(recs_by_slug, is_train=True, max_pure_part_blocks=4)
    s2 = _select_blocks_records(recs_by_slug, is_train=True, max_pure_part_blocks=4)
    assert s1 == s2
    assert sum(1 for recs in s1.values() for r in recs if r["is_pure_part_build"]) == 4
    assert sum(1 for recs in s1.values() for r in recs if not r["is_pure_part_build"]) == 1
    assert sum(1 for r in s1["b1"] if r["is_pure_part_build"]) == 2
    assert sum(1 for r in s1["b2"] if r["is_pure_part_build"]) == 2

    ap = build_cli_parser()
    a1 = ap.parse_args(["--task", "vlm_v3", "--out", "/tmp/data/v3", "--max-books", "3", "--include-test"])
    assert a1.task == "vlm_v3"
    assert a1.max_books == 3
    assert a1.include_test is True
    assert _resolve_vlm_out_dir(Path("/tmp/data/v3")) == Path("/tmp/data/v3/vlm_sft")
    assert _resolve_vlm_out_dir(Path("/tmp/data/v3/vlm_sft")) == Path("/tmp/data/v3/vlm_sft")


# ---------------------------------------------------------------------------
# 6. Real library smoke harvest (read-only against repo library/, writes to tmp_path)
# ---------------------------------------------------------------------------


def test_real_library_smoke_v3_blocks_and_structure_roundtrip(tmp_path: Path, monkeypatch):
    lib_root = Path(__file__).resolve().parents[1] / "library"
    if not (lib_root / "sources" / "crockett-trig-1896").is_dir():
        pytest.skip("real library not present")
    monkeypatch.setenv("DIGA_HOME", str(lib_root))

    # Zero leakage assertion on real library splits.toml
    train, val, test = resolve_splits(lib_root)
    assert set(train).isdisjoint(val)
    assert set(train).isdisjoint(test)
    assert set(val).isdisjoint(test)

    # Crockett p51: real display math + running-head markup round-trips cleanly
    crock_recs = _extract_page_blocks_records(lib_root, "crockett-trig-1896", 51)
    assert len(crock_recs) == 1
    assert crock_recs[0]["has_display_math"] is True
    assert crock_recs[0]["is_pure_part_build"] is False
    enc = encode_blocks(crock_recs[0]["payload"])
    assert "$$" in enc
    parsed = parse_blocks(enc)
    assert encode_blocks(parsed) == enc
    assert any(b["role"] == "display" and b["text"].startswith("$$") for b in parsed["blocks"])

    # Crockett p69 has 1 undecided issue on text -> cleanly excluded by n_undecided == 0
    assert _extract_page_blocks_records(lib_root, "crockett-trig-1896", 69) == []

    # Real Task F structure harvest on a couple of tables from a train spans book
    if (lib_root / "sources" / "tdc-fr-1867-1876-p1").is_dir():
        str_exs = _process_book_structure(
            (str(lib_root), "tdc-fr-1867-1876-p1", str(tmp_path / "str_smoke"), 3, [], 42, False, 1)
        )
        assert len(str_exs) == 3
        for e in str_exs:
            assert e["task"] == "structure"
            assert e["severity"] == "clean"
            assert (tmp_path / "str_smoke" / e["image"]).exists()
            ps = parse_structure(e["target"])
            assert ps["header"] or ps["roles"] or ps["spans"]
