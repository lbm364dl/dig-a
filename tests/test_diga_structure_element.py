"""Reading-ID separation for custom diga readers and structure.propose support for diga-suite roles and head_texts."""
from __future__ import annotations

import pymupdf
import pytest

from diga import cli, lib, structure
from diga.element import Element


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "tester")
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "synthetic table page")
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "unit test"]) == 0
    return tmp_path


def _cols(*names: str) -> list[dict]:
    return [{"id": n, "name": n} for n in names]


def _rows(col_ids: list[str], data: list[list[str]]) -> list[dict]:
    return [
        {"id": f"r{i + 1:03d}", "cells": dict(zip(col_ids, vals))}
        for i, vals in enumerate(data)
    ]


# ---- element.add_reading reading-ID separation -----------------------------------------------------------------------

def test_add_reading_separates_diga_variants_and_preserves_legacy_prefixes(book):
    el = Element(lib.Ref.parse("book/p1/t1"))
    cols = _cols("label", "c01", "c02")
    rows = _rows(["label", "c01", "c02"], [["France", "10", "20"], ["Total", "10", "20"]])

    rd_suite = el.add_reading("table", cols, rows, {"reader": "diga-suite", "model": "diga-suite-v1"}, "tester")
    rd_suite4 = el.add_reading("table", cols, rows, {"reader": "diga-suite:4bit", "model": "diga-suite:4bit-v1"}, "tester")
    rd_vlm = el.add_reading("table", cols, rows, {"reader": "diga-vlm", "model": "diga-vlm-v1"}, "tester")
    rd_vlm4 = el.add_reading("table", cols, rows, {"reader": "diga-vlm:4bit", "model": "diga-vlm:4bit-v1"}, "tester")
    rd_cloud = el.add_reading("table", cols, rows, {"reader": "vlm", "model": "cloud-vlm"}, "tester")
    rd_paddle = el.add_reading("table", cols, rows, {"reader": "paddle-vl", "model": "paddle"}, "tester")
    rd_ocr = el.add_reading("table", cols, rows, {"reader": "ocr"}, "tester")
    rd_textlayer = el.add_reading("table", cols, rows, {"reader": "textlayer"}, "tester")

    # Identical content across diga-suite vs diga-suite:4bit and diga-vlm vs diga-vlm:4bit gets distinct IDs and files
    assert rd_suite["id"] != rd_suite4["id"]
    assert rd_vlm["id"] != rd_vlm4["id"]
    assert rd_suite["id"].startswith("diga_suite-")
    assert rd_suite4["id"].startswith("diga_suite_4bit-")
    assert rd_vlm["id"].startswith("diga_vlm-")
    assert rd_vlm4["id"].startswith("diga_vlm_4bit-")

    # Both files exist independently on disk and preserve their distinct method metadata
    assert el.reading(rd_suite["id"])["method"]["reader"] == "diga-suite"
    assert el.reading(rd_suite4["id"])["method"]["reader"] == "diga-suite:4bit"
    assert el.reading(rd_vlm["id"])["method"]["reader"] == "diga-vlm"
    assert el.reading(rd_vlm4["id"])["method"]["reader"] == "diga-vlm:4bit"

    # Existing short reader prefixes remain byte-for-byte identical
    hash8 = rd_cloud["id"].split("-", 1)[1]
    assert len(hash8) == 8
    assert rd_cloud["id"] == f"vlm-{hash8}"
    assert rd_paddle["id"] == f"paddle_vl-{hash8}"
    assert rd_ocr["id"] == f"ocr-{hash8}"
    assert rd_textlayer["id"] == f"textlayer-{hash8}"

    # A reader name with a separator at char 16 leaves no trailing underscore before the hash
    rd_sep = el.add_reading("table", cols, rows, {"reader": "alpha-beta-gamm-delta"}, "tester")
    assert rd_sep["id"] == f"alpha_beta_gamm-{hash8}"


# ---- structure.propose with diga-suite method['roles'] and method['head_texts'] --------------------------------------

def test_propose_uses_diga_suite_head_texts_and_list_roles_and_applies_cleanly(book, tmp_path):
    el = Element(lib.Ref.parse("book/p1/t2"))
    cols = _cols("label", "c01", "c02")
    rows = _rows(
        ["label", "c01", "c02"],
        [
            ["ASIE", "-", "-"],                         # dashes in figure cols: infer_role sees 'data', method role gives 'section'
            ["Birmanie", "9", "13"],
            ["Europe", "9", "13"],                      # single-row subtotal: not in _arith_totals, method role gives 'subtotal'
            ["HÉMISPHÈRE SUD", "1928-29", "1933-34"],   # in-body head row
            ["Monde", "25", "40"],                      # non-_TOTAL_WORDS total, sum does not close
        ],
    )
    el.add_reading(
        "table",
        cols,
        rows,
        {
            "reader": "diga-suite:4bit",
            "model": "diga-suite:4bit-v1",
            "head_texts": ["PAYS", "1934", "1935"],
            "roles": ["section", None, "subtotal", "head", "total"],
        },
        "tester",
    )

    st = el.state()
    lines = structure.propose(el, st)
    text = "\n".join(lines)

    assert "^1 PAYS = label" in lines
    assert "^1 1934 = c01" in lines
    assert "^1 1935 = c02" in lines

    parsed = structure.parse_structure(text, st)
    assert [(h["text"], h["cols"], h["levels"]) for h in parsed["header"]] == [
        ("PAYS", ["label"], [1, 1]),
        ("1934", ["c01"], [1, 1]),
        ("1935", ["c02"], [1, 1]),
    ]
    assert {r: role for r, role, _wide in parsed["roles"]} == {
        "r001": "section",
        "r003": "subtotal",
        "r004": "head",
        "r005": "total",
    }

    # Proposed structure applies cleanly with zero edits
    sfile = tmp_path / "proposed.txt"
    sfile.write_text(text + "\n", encoding="utf-8")
    assert cli.main(["structure", "book/p1/t2", "--apply", str(sfile), "--seen", "printed head and roles"]) == 0
    applied = el.state()
    assert [h["text"] for h in applied["header"]] == ["PAYS", "1934", "1935"]
    assert {r: v["role"] for r, v in applied["roles"].items()} == {
        "r001": "section",
        "r003": "subtotal",
        "r004": "head",
        "r005": "total",
    }


def test_propose_uses_dict_roles_and_multilevel_head_texts(book):
    """Real gft_to_diga_reading emits method['roles'] as {row_id: role} and multi-level head_texts joined by ' / '."""
    el = Element(lib.Ref.parse("book/p1/t3"))
    cols = _cols("label", "cg_brut", "cg_net", "cg_val")
    rows = _rows(
        ["label", "cg_brut", "cg_net", "cg_val"],
        [
            ["EUROPE", "-", "-", "-"],
            ["Note: en milliers", "", "", ""],
            ["France", "50", "45", "120"],
            ["Report", "50", "45", "120"],
        ],
    )
    el.add_reading(
        "table",
        cols,
        rows,
        {
            "reader": "diga-suite:4bit",
            "model": "diga-suite:4bit-v1",
            "head_texts": [
                "PAYS",
                "COMMERCE GÉNÉRAL / au brut",
                "COMMERCE GÉNÉRAL / au net",
                "COMMERCE GÉNÉRAL / VALEURS",
            ],
            "roles": {"r001": "section", "r002": "note", "r004": "carried"},
        },
        "tester",
    )

    st = el.state()
    lines = structure.propose(el, st, head={"cells": [], "why": "no OCR words above first row"})
    parsed = structure.parse_structure("\n".join(lines), st)

    assert structure.check_header(parsed["header"], st["columns"]) == []
    assert structure.leaf_paths(parsed["header"], st["columns"]) == {
        "label": ["PAYS"],
        "cg_brut": ["COMMERCE GÉNÉRAL", "au brut"],
        "cg_net": ["COMMERCE GÉNÉRAL", "au net"],
        "cg_val": ["COMMERCE GÉNÉRAL", "VALEURS"],
    }
    assert ("COMMERCE GÉNÉRAL", ["cg_brut", "cg_net", "cg_val"], [1, 1]) in [
        (h["text"], h["cols"], h["levels"]) for h in parsed["header"]
    ]
    assert {r: (role, wide) for r, role, wide in parsed["roles"]} == {
        "r001": ("section", False),
        "r002": ("note", True),
        "r004": ("carried", False),
    }


def test_propose_fills_only_bare_ocr_header_columns_and_never_overrides_donor(book):
    el = Element(lib.Ref.parse("book/p1/t4"))
    cols = _cols("label", "c01", "c02")
    rows = _rows(["label", "c01", "c02"], [["France", "10", "20"]])
    el.add_reading(
        "table",
        cols,
        rows,
        {
            "reader": "diga-suite:4bit",
            "head_texts": ["PAYS", "1934", "1935"],
        },
        "tester",
    )
    st = el.state()

    # Partial OCR head: c01 and c02 read by OCR, label missed -> label filled from head_texts, OCR cells kept
    ocr_head = {
        "cells": [
            {"text": "Année 1934", "cols": ["c01"], "levels": [1, 1]},
            {"text": "Année 1935", "cols": ["c02"], "levels": [1, 1]},
        ],
        "lines": 1,
    }
    parsed_ocr = structure.parse_structure("\n".join(structure.propose(el, st, head=ocr_head)), st)
    assert structure.check_header(parsed_ocr["header"], st["columns"]) == []
    assert {(h["text"], tuple(h["cols"])) for h in parsed_ocr["header"]} == {
        ("PAYS", ("label",)),
        ("Année 1934", ("c01",)),
        ("Année 1935", ("c02",)),
    }

    # Donor head: bare label column is intentionally left bare (not overwritten by head_texts)
    donor_head = {
        "cells": [
            {"text": "1934", "cols": ["c01"], "levels": [1, 1]},
            {"text": "1935", "cols": ["c02"], "levels": [1, 1]},
        ],
        "lines": 1,
        "from": "book/p1/other",
        "agrees": "100%",
    }
    parsed_donor = structure.parse_structure("\n".join(structure.propose(el, st, head=donor_head)), st)
    assert {(h["text"], tuple(h["cols"])) for h in parsed_donor["header"]} == {
        ("1934", ("c01",)),
        ("1935", ("c02",)),
    }


def test_propose_role_precedence_validation_edits_and_renames(book):
    el = Element(lib.Ref.parse("book/p1/t5"))
    cols = _cols("label", "c01", "c02")
    rows = _rows(
        ["label", "c01", "c02"],
        [
            ["027. — BORATE", "", ""],       # ITEM_HEAD wins ('item') over method role 'section'
            ["France", "10", "20"],
            ["Spain", "5", "10"],
            ["Europe", "15", "30"],          # _arith_totals wins ('subtotal') over method role 'carried'
            ["Peru", "2", "3"],
            ["World", "17", "33"],           # _arith_totals wins ('total') over method role 'section'
            ["Total", "99", "88"],           # infer_role ('total') wins over method role 'section'
            ["Summary", "50", "60"],         # valid method role 'total' (will be edited to test text-match guard)
            ["InvalidRoleRow", "1", "2"],    # invalid role string must be ignored
            ["DataRoleRow", "3", "4"],       # 'data' role must not emit a line
            ["RecordedRow", "7", "8"],       # already recorded in st['roles']
        ],
    )
    el.add_reading(
        "table",
        cols,
        rows,
        {
            "reader": "diga-suite:4bit",
            "head_texts": ["PAYS", "1934", "1935"],
            "roles": [
                "section",
                None,
                None,
                "carried",
                None,
                "section",
                "section",
                "total",
                "not_a_real_role",
                "data",
                "total",
            ],
        },
        "tester",
    )
    assert cli.main(["role", "book/p1/t5/r011", "--as", "mean"]) == 0
    assert cli.main(["rename-column", "book/p1/t5", "c01", "y1934", "--reason", "printed year"]) == 0

    st = el.state()
    parsed = structure.parse_structure("\n".join(structure.propose(el, st)), st)
    assert [(h["text"], h["cols"]) for h in parsed["header"]] == [
        ("PAYS", ["label"]),
        ("1934", ["y1934"]),
        ("1935", ["c02"]),
    ]
    role_map = {r: role for r, role, _wide in parsed["roles"]}
    assert role_map == {
        "r001": "item",
        "r004": "subtotal",
        "r006": "total",
        "r007": "total",
        "r008": "total",
        "r011": "mean",
    }
    assert "r009" not in role_map
    assert "r010" not in role_map

    # Once r008's label is edited away from the base reading, method['roles'] no longer applies to it
    assert cli.main(["fix", "book/p1/t5/r008/label", "--to", "Belgium", "--seen", "Belgium", "--reason", "label fix"]) == 0
    st2 = el.state()
    parsed2 = structure.parse_structure("\n".join(structure.propose(el, st2)), st2)
    assert "r008" not in {r for r, _role, _wide in parsed2["roles"]}


def test_propose_ignores_contents_counter_dict_and_keeps_legacy_vlm_identical(book):
    # Legacy vlm reading with no roles / head_texts: column-id drafting unchanged
    el_vlm = Element(lib.Ref.parse("book/p1/t6"))
    cols = _cols("label", "tons_british", "tons_imported", "value_total")
    rows = _rows(["label", "tons_british", "tons_imported", "value_total"], [["France", "10", "5", "15"]])
    el_vlm.add_reading("table", cols, rows, {"reader": "vlm", "model": "legacy-vlm"}, "tester")

    lines = structure.propose(el_vlm, el_vlm.state())
    assert "^1 tons = tons_british..tons_imported" in lines
    assert "^2 british = tons_british" in lines
    assert "^2 imported = tons_imported" in lines
    assert "^1-2 value_total = value_total" in lines
    assert not any(l.startswith("role ") for l in lines)

    # contents-style counter dict in method['roles'] ({role_name: int}) must never crash or emit bogus roles
    el_cnt = Element(lib.Ref.parse("book/p1/t7"))
    el_cnt.add_reading(
        "table",
        _cols("label", "c01"),
        _rows(["label", "c01"], [["Chapter 1", "12"]]),
        {"reader": "vlm", "roles": {"entry": 1, "section": 0}},
        "tester",
    )
    lines_cnt = structure.propose(el_cnt, el_cnt.state())
    assert not any(l.startswith("role ") for l in lines_cnt)


def test_propose_neighbour_header_uses_head_texts_to_suppress_false_checks_and_keep_real_changes(book):
    el = Element(lib.Ref.parse("book/p1/t8"))
    cols = _cols("label", "c01", "c02", "y1847")
    rows = _rows(["label", "c01", "c02", "y1847"], [["France", "10", "20", "30"]])
    el.add_reading(
        "table",
        cols,
        rows,
        {
            "reader": "diga-suite:4bit",
            "head_texts": [
                "Pays de provenance.",
                "OUVRAGES / Quantités (kilogr.)",
                "OUVRAGES / Valeurs actuelles.",
                "Années 1847 à 1856 / 1848.",
            ],
        },
        "tester",
    )
    st = el.state()
    donor_head = {
        "from": "book/p1/prev",
        "agrees": "25% of its words match",
        "lines": 2,
        "cells": [
            {"text": "PAYS DE PROVENANCE", "cols": ["label"], "levels": [1, 2]},
            {"text": "NUMÉRAIRE", "cols": ["c01", "c02"], "levels": [1, 1]},
            {"text": "Quantités (kilogr.)", "cols": ["c01"], "levels": [2, 2]},
            {"text": "Valeurs officielles", "cols": ["c02"], "levels": [2, 2]},
            {"text": "1847", "cols": ["y1847"], "levels": [1, 2]},
        ],
        "unseen": {0: "", 1: "garbled", 2: "", 3: "Val.", 4: ""},
    }
    unseen_before = dict(donor_head["unseen"])
    lines = structure.propose(el, st, head=donor_head)

    # Caller's head dict is never mutated in place
    assert donor_head["unseen"] == unseen_before

    by_prefix = {ln.split("  #", 1)[0]: ln for ln in lines if ln.startswith("^")}
    # Matches head_texts after case/punctuation normalization -> false # CHECK: suppressed
    assert "# CHECK:" not in by_prefix["^1-2 PAYS DE PROVENANCE = label"]
    assert "# CHECK:" not in by_prefix["^2 Quantités (kilogr.) = c01"]
    # Genuine header changes -> # CHECK: preserved
    assert "# CHECK: the page reads here 'garbled'" in by_prefix["^1 NUMÉRAIRE = c01..c02"]
    assert "# CHECK: the page reads here 'Val.'" in by_prefix["^2 Valeurs officielles = c02"]
    # Year '1847' must NOT falsely match 'Années 1847 à 1856 / 1848.'
    assert "# CHECK: no printed word found over these columns" in by_prefix["^1-2 1847 = y1847"]

    # Year range '1847-1848' must NOT falsely match via unordered bag-of-words across segments
    donor_head_range = {
        **donor_head,
        "cells": [*donor_head["cells"][:-1], {"text": "1847-1848", "cols": ["y1847"], "levels": [1, 2]}],
        "unseen": {4: ""},
    }
    lines_range = structure.propose(el, st, head=donor_head_range)
    by_prefix_range = {ln.split("  #", 1)[0]: ln for ln in lines_range if ln.startswith("^")}
    assert "# CHECK: no printed word found over these columns" in by_prefix_range["^1-2 1847-1848 = y1847"]

    # Matching year '1848' against segment '1848.' suppresses # CHECK:
    donor_head2 = {
        **donor_head,
        "cells": [*donor_head["cells"][:-1], {"text": "1848", "cols": ["y1847"], "levels": [1, 2]}],
        "unseen": {4: ""},
    }
    lines2 = structure.propose(el, st, head=donor_head2)
    by_prefix2 = {ln.split("  #", 1)[0]: ln for ln in lines2 if ln.startswith("^")}
    assert "# CHECK:" not in by_prefix2["^1-2 1848 = y1847"]
