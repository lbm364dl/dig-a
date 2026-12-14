"""Offline unit tests for dig-a's continuous self-improvement dataset harvester and Vertex trainers."""
from __future__ import annotations

import hashlib
import inspect
import json
from pathlib import Path
import random
import subprocess
import tarfile

import numpy as np
from PIL import Image
import pymupdf
import pytest

from diga.models.dataset import (
    PRE_HARNESS_ALLOW,
    SPLITS_TOML,
    TEST_BOOKS,
    TRAIN_BOOKS,
    VAL_BOOKS,
    _extract_element_record,
    _process_book_cells,
    _process_book_vlm,
    build_cell_dataset,
    build_vlm_dataset,
    is_book_harness_allowed,
    load_splits_config,
    resolve_splits,
)
from diga.models.format import TABLE_PROMPT
from diga.models import vertex
from diga.models.vertex import (
    DEFAULT_BUCKET,
    DEFAULT_PROJECT,
    render_vertex_script,
    submit_vertex_job,
    upload_code_bundle,
    upload_dataset_tar,
)


def _make_source(
    lib_root: Path,
    slug: str,
    sha256: str,
    *,
    with_harness: bool = True,
    pdf_pages: int = 0,
) -> Path:
    sdir = lib_root / "sources" / slug
    sdir.mkdir(parents=True, exist_ok=True)
    if pdf_pages > 0:
        blobs = lib_root / "blobs"
        blobs.mkdir(parents=True, exist_ok=True)
        doc = pymupdf.open()
        for p_i in range(pdf_pages):
            pg = doc.new_page(width=400, height=500)
            pg.insert_text((40, 80), f"{slug} p{p_i + 1}  1 234  56.7")
            pg.insert_text((40, 140), f"2) 4 358  987")
            pg.insert_text((40, 200), f"Total  5 592  1 043.7")
        pdf_bytes = doc.tobytes()
        doc.close()
        sha256 = hashlib.sha256(pdf_bytes).hexdigest()
        (blobs / f"{sha256}.pdf").write_bytes(pdf_bytes)
    (sdir / "source.json").write_text(
        json.dumps({"slug": slug, "sha256": sha256, "pdf_pages": max(1, pdf_pages)})
    )
    if with_harness:
        (sdir / "harness.toml").write_text(f'[book]\nslug = "{slug}"\n')
    return sdir


# ---------------------------------------------------------------------------
# 1. Immutable split lock registry & zero-leakage auto-discovery
# ---------------------------------------------------------------------------


def test_splits_toml_schema_and_auto_discovery(tmp_path: Path):
    cfg = load_splits_config()
    assert SPLITS_TOML.exists()
    assert set(cfg["locked_test"]) == {
        "iia-1938-39",
        "censo-ejidal-mx-1935",
        "tdc-fr-1847-1856-p1",
        "anuario-es-1908",
        "volkstelling-nl-1849-fri",
    }
    assert set(cfg["locked_val"]) == {"fao-crops-1961", "anuario-es-1923"}
    assert cfg["edition_groups"]["mulhall-dictionary-1903"] == "mulhall-dictionary-1899"
    assert {"crockett-trig-1896", "anuario-es-1923", "mulhall-dictionary-1899", "mulhall-dictionary-1903"} <= PRE_HARNESS_ALLOW

    # Create a mock library containing locked val/test books, mulhall-1903, and a brand-new book
    _make_source(tmp_path, "iia-1938-39", "sha_test_iia")
    _make_source(tmp_path, "anuario-es-1908", "sha_test_es")
    _make_source(tmp_path, "fao-crops-1961", "sha_val_fao")
    _make_source(tmp_path, "anuario-es-1923", "sha_val_es", with_harness=False)
    _make_source(tmp_path, "mulhall-dictionary-1899", "sha_mul_1899")
    _make_source(tmp_path, "mulhall-dictionary-1903", "sha_mul_1903", with_harness=False)
    _make_source(tmp_path, "brand-new-census-1911", "sha_brand_new")

    train, val, test = resolve_splits(tmp_path)

    # New book auto-discovers into train
    assert "brand-new-census-1911" in train
    # Edition group companion stays strictly in train (never val or test)
    assert "mulhall-dictionary-1899" in train
    assert "mulhall-dictionary-1903" in train
    assert "mulhall-dictionary-1903" not in val
    assert "mulhall-dictionary-1903" not in test
    # Locked test and val books never enter train
    for slug in TEST_BOOKS:
        assert slug in test
        assert slug not in train
    for slug in VAL_BOOKS:
        assert slug in val
        assert slug not in train
    assert set(train).isdisjoint(val)
    assert set(train).isdisjoint(test)
    assert set(val).isdisjoint(test)
    # Backward-compatible constants remain exported
    assert "mulhall-dictionary-1903" in TRAIN_BOOKS
    # Pre-harness allow-list governs harnessless books
    assert is_book_harness_allowed(tmp_path, "mulhall-dictionary-1903")
    assert is_book_harness_allowed(tmp_path, "anuario-es-1923")
    _make_source(tmp_path, "unharnessed-scratch", "sha_scratch", with_harness=False)
    assert not is_book_harness_allowed(tmp_path, "unharnessed-scratch")


def test_resolve_splits_blocks_duplicate_sha256_straddling_train_and_test(tmp_path: Path):
    _make_source(tmp_path, "iia-1938-39", "deadbeef" * 8)
    _make_source(tmp_path, "iia-1938-39-rescan-alias", "deadbeef" * 8)
    with pytest.raises(AssertionError, match="sha256"):
        resolve_splits(tmp_path)


def test_resolve_splits_blocks_duplicate_sha256_straddling_train_and_val(tmp_path: Path):
    _make_source(tmp_path, "fao-crops-1961", "cafebabe" * 8)
    _make_source(tmp_path, "fao-crops-1961-copy", "cafebabe" * 8)
    with pytest.raises(AssertionError, match="sha256"):
        resolve_splits(tmp_path)


def test_resolve_splits_locks_edition_group_into_test_when_target_is_locked(tmp_path: Path):
    custom_toml = tmp_path / "custom_splits.toml"
    custom_toml.write_text(
        'locked_test = ["iia-1938-39"]\n'
        'locked_val = ["fao-crops-1961"]\n'
        'pre_harness_allow = []\n'
        '[edition_groups]\n'
        '"iia-1938-39-second-scan" = "iia-1938-39"\n'
    )
    _make_source(tmp_path, "iia-1938-39", "sha_a")
    _make_source(tmp_path, "iia-1938-39-second-scan", "sha_b")
    _make_source(tmp_path, "new-train-book", "sha_c")

    train, val, test = resolve_splits(tmp_path, splits_path=custom_toml)
    assert "iia-1938-39-second-scan" in test
    assert "iia-1938-39-second-scan" not in train
    assert "new-train-book" in train


# ---------------------------------------------------------------------------
# 2. Data hygiene, pinbox overlay, two-pass hard-first harvest & val shuffle
# ---------------------------------------------------------------------------


def _add_table_element(
    lib_root: Path,
    slug: str,
    page: int,
    el_name: str,
    rows: list[dict],
    *,
    retire: bool = False,
    pin_cells: list[dict] | None = None,
    pinboxes: list[tuple[str, str, list[float], str]] | None = None,
    corrections: list[tuple[str, str, str, str]] | None = None,
) -> None:
    import os

    os.environ["DIGA_HOME"] = str(lib_root)
    from diga import element, lib, pin

    ref = lib.Ref(slug, page, el_name)
    el = element.Element(ref)
    cols = [{"id": "label", "name": "label"}, {"id": "c01", "name": "c01"}, {"id": "c02", "name": "c02"}]
    el.add_reading("table", cols, rows, {"reader": "test"}, by="test")

    for r_id, c_id, _before, after in corrections or []:
        el.correct(r_id, c_id, after, by="test", reason="verified fix", seen=after)

    if pin_cells is not None:
        el_dir = lib_root / "sources" / slug / "pages" / f"{page:04d}" / el_name
        st = el.state()
        (el_dir / "pin.json").write_text(
            json.dumps(
                {
                    "version": st["version"],
                    "fp": pin.fingerprint(st),
                    "code": pin.PIN_CODE,
                    "kind": "table",
                    "cells": pin_cells,
                    "header": [],
                }
            )
        )

    for r_id, c_id, box, src in pinboxes or []:
        pin.set_agent_box(el, r_id, c_id, box, by="test", src=src)

    if retire:
        el._append("retire", "test", reason="superseded duplicate")


def test_retired_and_working_copy_elements_excluded_and_pinbox_overlay_kept(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path))
    _make_source(tmp_path, "hygiene-book", "", pdf_pages=1)

    rows = [
        {"id": "r001", "cells": {"label": "France", "c01": "1 234", "c02": "56.7"}},
        {"id": "r002", "cells": {"label": "Espagne", "c01": "2) 4 358", "c02": "987"}},
    ]
    # Live element with NO pin.json, only pinbox agent + reading boxes (status becomes 'no_token')
    _add_table_element(
        tmp_path,
        "hygiene-book",
        1,
        "t01",
        rows,
        pinboxes=[
            ("r001", "c01", [100.0, 140.0, 260.0, 190.0], "reading:rd01"),
            ("r002", "c01", [100.0, 260.0, 260.0, 310.0], "agent"),
        ],
    )
    # Retired element -> MUST be excluded
    _add_table_element(
        tmp_path,
        "hygiene-book",
        1,
        "t02",
        rows,
        retire=True,
        pinboxes=[("r001", "c01", [100.0, 140.0, 260.0, 190.0], "agent")],
    )
    # Working copies -> MUST be excluded
    for wc_name in ("raw_t01", "scratch_t02", "tmp_table"):
        _add_table_element(
            tmp_path,
            "hygiene-book",
            1,
            wc_name,
            rows,
            pinboxes=[("r001", "c01", [100.0, 140.0, 260.0, 190.0], "agent")],
        )

    live_rec = _extract_element_record(tmp_path, "hygiene-book", 1, "t01")
    assert live_rec is not None
    assert (0, 1) in live_rec["cell_boxes"]
    assert (1, 1) in live_rec["cell_boxes"]
    assert live_rec["cell_how"][(0, 1)] == "reading"
    assert live_rec["cell_how"][(1, 1)] == "agent"

    # Retired and working copy elements return None
    assert _extract_element_record(tmp_path, "hygiene-book", 1, "t02") is None
    assert _extract_element_record(tmp_path, "hygiene-book", 1, "raw_t01") is None
    assert _extract_element_record(tmp_path, "hygiene-book", 1, "scratch_t02") is None
    assert _extract_element_record(tmp_path, "hygiene-book", 1, "tmp_table") is None

    # Harvest crops from hygiene-book: only t01 appears, and both pinbox reading/agent cells are harvested!
    out_dir = tmp_path / "out_cells"
    recs = _process_book_cells((str(tmp_path), "hygiene-book", str(out_dir), 50, 150, 7, True))
    assert len(recs) == 2
    assert {r["element"] for r in recs} == {"t01"}
    assert {r["text"] for r in recs} == {"1 234", "2) 4 358"}


def test_two_pass_hard_first_harvests_all_hard_and_key_cells_across_all_pages(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path))
    _make_source(tmp_path, "hard-book", "", pdf_pages=3)

    # Place 2 hard/key cells + 3 normal cells on EACH of 3 pages (total: 6 hard/key, 9 normal)
    for pnum in (1, 2, 3):
        rows = [
            {"id": "r001", "cells": {"label": f"RowA{pnum}", "c01": f"10{pnum}", "c02": f"20{pnum}"}},
            {"id": "r002", "cells": {"label": f"RowB{pnum}", "c01": f"2) 30{pnum}", "c02": f"40{pnum}"}},
        ]
        pinboxes = [
            ("r001", "label", [80.0, 130.0, 220.0, 180.0], "agent"),
            ("r001", "c01", [240.0, 130.0, 360.0, 180.0], "reading:rd1"),
            ("r001", "c02", [380.0, 130.0, 500.0, 180.0], "agent"),
            ("r002", "c01", [240.0, 250.0, 360.0, 300.0], "agent"),
            ("r002", "c02", [380.0, 250.0, 500.0, 300.0], "agent"),
        ]
        _add_table_element(
            tmp_path,
            "hard-book",
            pnum,
            "t01",
            rows,
            pinboxes=pinboxes,
            corrections=[("r001", "c01", f"10{pnum}", f"99{pnum}")],  # 1 hard cell per page + 1 key cell (r002/c01)
        )

    out_dir = tmp_path / "out_hard"
    # Even with max_cells=4 (< 6 total hard+key), Pass 1 must harvest 100% of hard & key across ALL 3 pages!
    recs_small = _process_book_cells((str(tmp_path), "hard-book", str(out_dir), 4, 150, 99, True))
    hard_recs = [r for r in recs_small if r["is_hard"]]
    key_recs = [r for r in recs_small if r["is_key"]]
    assert {r["page"] for r in hard_recs} == {1, 2, 3}
    assert len(hard_recs) == 3
    assert len(key_recs) == 3
    assert len(recs_small) == 6  # uncapped Pass 1; Pass 2 adds 0 since len >= max_cells

    # With max_cells=10, Pass 1 takes all 6 hard+key, Pass 2 fills exact 4 remaining without duplicates!
    out_dir2 = tmp_path / "out_hard2"
    recs_fill = _process_book_cells((str(tmp_path), "hard-book", str(out_dir2), 10, 150, 99, True))
    assert len(recs_fill) == 10
    assert sum(1 for r in recs_fill if r["is_hard"]) == 3
    assert sum(1 for r in recs_fill if r["is_key"]) == 3
    keys = [(r["page"], r["element"], r["row"], r["col"]) for r in recs_fill]
    assert len(keys) == len(set(keys))


def test_build_cell_dataset_shuffles_val_manifest_deterministically(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path))
    for slug in ("fao-crops-1961", "anuario-es-1923"):
        _make_source(tmp_path, slug, "", with_harness=(slug == "fao-crops-1961"), pdf_pages=1)
        rows = [
            {"id": f"r{i:03d}", "cells": {"label": f"Item{i}", "c01": f"{100 + i}", "c02": f"{200 + i}"}}
            for i in range(1, 9)
        ]
        pinboxes = []
        for i in range(1, 9):
            y0 = 100.0 + i * 40.0
            pinboxes.append((f"r{i:03d}", "c01", [240.0, y0, 360.0, y0 + 25.0], "agent"))
            pinboxes.append((f"r{i:03d}", "c02", [380.0, y0, 500.0, y0 + 25.0], "agent"))
        _add_table_element(tmp_path, slug, 1, "t01", rows, pinboxes=pinboxes)

    out1 = tmp_path / "ds1"
    out2 = tmp_path / "ds2"
    build_cell_dataset(tmp_path, out1, val_per_book=16, dpi=150, workers=1)
    build_cell_dataset(tmp_path, out2, val_per_book=16, dpi=150, workers=1)

    m1 = [json.loads(ln) for ln in (out1 / "val" / "manifest.jsonl").read_text().splitlines() if ln.strip()]
    m2 = [json.loads(ln) for ln in (out2 / "val" / "manifest.jsonl").read_text().splitlines() if ln.strip()]
    assert len(m1) == 32
    # Bit-for-bit deterministic shuffle across runs
    assert [r["image"] for r in m1] == [r["image"] for r in m2]
    # Interleaved across BOTH val books (never ordered contiguously by book!)
    slugs = [r["slug"] for r in m1]
    assert set(slugs[:10]) == {"fao-crops-1961", "anuario-es-1923"}


def _add_custom_element(
    lib_root: Path,
    slug: str,
    page: int,
    el_name: str,
    cols: list[dict],
    rows: list[dict],
    *,
    kind: str = "table",
    pinboxes: list[tuple[str, str, list[float], str]] | None = None,
) -> None:
    import os

    os.environ["DIGA_HOME"] = str(lib_root)
    from diga import element, lib, pin

    el = element.Element(lib.Ref(slug, page, el_name))
    el.add_reading(kind, cols, rows, {"reader": "test"}, by="test")
    for r_id, c_id, box, src in pinboxes or []:
        pin.set_agent_box(el, r_id, c_id, box, by="test", src=src)


def test_process_book_cells_excludes_non_table_elements_and_tags_ditto_and_key_style(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path))
    assert inspect.signature(build_cell_dataset).parameters["train_per_book"].default == 18000

    _make_source(tmp_path, "clean-cells-book", "", pdf_pages=1)
    # Real 3-column table with regular figure, ditto '»', non-caret keys, and caret key
    tbl_rows = [
        {"id": "r001", "cells": {"label": "France", "c01": "1 234", "c02": "»"}},
        {"id": "r002", "cells": {"label": "Totaux §)", "c01": "2) 4 358", "c02": "^1^ 987"}},
    ]
    _add_table_element(
        tmp_path,
        "clean-cells-book",
        1,
        "t01",
        tbl_rows,
        pinboxes=[
            ("r001", "c01", [220.0, 120.0, 340.0, 170.0], "agent"),
            ("r001", "c02", [380.0, 120.0, 440.0, 170.0], "agent"),
            ("r002", "label", [40.0, 220.0, 200.0, 270.0], "agent"),
            ("r002", "c01", [220.0, 220.0, 340.0, 270.0], "agent"),
            ("r002", "c02", [380.0, 220.0, 500.0, 270.0], "agent"),
        ],
    )
    # Non-table elements that MUST be excluded from cell_crops (prose, footnotes, heads, contents, 1-col text)
    two_col = [{"id": "key", "name": "key"}, {"id": "text", "name": "text"}]
    two_col_rows = [{"id": "r001", "cells": {"key": "1)", "text": "Long prose footnote line"}}]
    for bad_el in ("text", "footnotes", "footnote_01", "fn01", "head", "head_01", "contents"):
        _add_custom_element(
            tmp_path,
            "clean-cells-book",
            1,
            bad_el,
            two_col,
            two_col_rows,
            pinboxes=[("r001", "text", [60.0, 320.0, 420.0, 360.0], "agent")],
        )
    # Single-column element named like a table (is_text=True) MUST also be excluded
    _add_custom_element(
        tmp_path,
        "clean-cells-book",
        1,
        "t02",
        [{"id": "text", "name": "text"}],
        [{"id": "r001", "cells": {"text": "Running paragraph line"}}],
        pinboxes=[("r001", "text", [60.0, 380.0, 420.0, 420.0], "agent")],
    )

    for hard_first in (True, False):
        out_dir = tmp_path / f"out_{hard_first}"
        recs = _process_book_cells((str(tmp_path), "clean-cells-book", str(out_dir), 50, 150, 11, hard_first))
        assert {r["element"] for r in recs} == {"t01"}
        by_text = {r["text"]: r for r in recs}
        assert set(by_text.keys()) == {"1 234", "»", "Totaux §)", "2) 4 358", "^1^ 987"}
        assert by_text["»"]["is_ditto"] is True
        assert by_text["»"]["is_key"] is False
        assert by_text["»"]["key_style"] is None
        assert by_text["1 234"]["is_ditto"] is False
        assert by_text["1 234"]["key_style"] is None
        assert by_text["2) 4 358"]["is_key"] is True
        assert by_text["2) 4 358"]["key_style"] == "non_caret"
        assert by_text["Totaux §)"]["is_key"] is True
        assert by_text["Totaux §)"]["key_style"] == "non_caret"
        assert by_text["^1^ 987"]["is_key"] is True
        assert by_text["^1^ 987"]["key_style"] == "caret"


def test_process_book_vlm_routes_footnotes_adds_hints_and_dual_priority_copies(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path))
    assert inspect.signature(build_vlm_dataset).parameters["train_tables_per_book"].default == 550

    slug = "tdc-fr-1867-1876-p1"
    _make_source(tmp_path, slug, "", pdf_pages=16)
    cols = [
        {"id": "label", "name": "Pays"},
        {"id": "c01", "name": "1867"},
        {"id": "c02", "name": "1876"},
    ]
    fn_cols = [{"id": "key", "name": "key"}, {"id": "text", "name": "text"}]
    for pnum in range(1, 17):
        rows = [
            {"id": "r001", "cells": {"label": "France", "c01": "1 234", "c02": "56.7"}},
            {"id": "r002", "cells": {"label": "Nord\nSud", "c01": "»", "c02": "987"}},
            {"id": "r003", "cells": {"label": "Total", "c01": "1 234", "c02": "1 043.7"}},
        ]
        _add_custom_element(
            tmp_path,
            slug,
            pnum,
            "t01",
            cols,
            rows,
            pinboxes=[
                ("r001", "label", [40.0, 120.0, 180.0, 160.0], "agent"),
                ("r001", "c01", [220.0, 120.0, 320.0, 160.0], "agent"),
                ("r001", "c02", [360.0, 120.0, 460.0, 160.0], "agent"),
                ("r002", "label", [40.0, 200.0, 180.0, 240.0], "agent"),
                ("r002", "c01", [220.0, 200.0, 320.0, 240.0], "agent"),
                ("r002", "c02", [360.0, 200.0, 460.0, 240.0], "agent"),
                ("r003", "label", [40.0, 280.0, 180.0, 320.0], "agent"),
                ("r003", "c01", [220.0, 280.0, 320.0, 320.0], "agent"),
                ("r003", "c02", [360.0, 280.0, 460.0, 320.0], "agent"),
            ],
        )
        # 2-column footnotes & head MUST be routed out of Task B (table)!
        fn_rows = [
            {"id": "r001", "cells": {"key": "1)", "text": "Note one."}},
            {"id": "r002", "cells": {"key": "2)", "text": "Note two."}},
            {"id": "r003", "cells": {"key": "3)", "text": "Note three."}},
        ]
        _add_custom_element(
            tmp_path,
            slug,
            pnum,
            "footnotes",
            fn_cols,
            fn_rows,
            pinboxes=[
                ("r001", "text", [40.0, 700.0, 600.0, 730.0], "agent"),
                ("r002", "text", [40.0, 740.0, 600.0, 770.0], "agent"),
                ("r003", "text", [40.0, 780.0, 600.0, 810.0], "agent"),
            ],
        )
        _add_custom_element(
            tmp_path,
            slug,
            pnum,
            "head_01",
            fn_cols,
            fn_rows,
            pinboxes=[
                ("r001", "text", [40.0, 20.0, 600.0, 50.0], "agent"),
                ("r002", "text", [40.0, 55.0, 600.0, 80.0], "agent"),
                ("r003", "text", [40.0, 85.0, 600.0, 110.0], "agent"),
            ],
        )

    out_dir = tmp_path / "vlm_out"
    exs = _process_book_vlm((str(tmp_path), slug, str(out_dir), 40, 10, [], 1234))
    tbl_exs = [e for e in exs if e["task"] == "table"]
    txt_exs = [e for e in exs if e["task"] == "text"]

    assert tbl_exs
    assert {e["element"] for e in tbl_exs} == {"t01"}
    assert any(e["element"] in ("footnotes", "head_01") for e in txt_exs)

    # Every tdc-fr / ditto page emits BOTH a clean AND a phone_photo/extreme copy
    by_page: dict[int, list[str]] = {}
    for e in tbl_exs:
        assert e["has_ditto"] is True
        assert e["has_multiline"] is True
        by_page.setdefault(e["page"], []).append(e["severity"])
    assert all(
        "clean" in sevs and any(s in ("phone_photo", "extreme") for s in sevs)
        for sevs in by_page.values()
    )

    # Deterministic ~35% schema-hinted prompts while the rest stay bare TABLE_PROMPT
    hinted = [e for e in tbl_exs if e["has_hint"]]
    bare = [e for e in tbl_exs if not e["has_hint"]]
    assert hinted and bare
    assert all(e["prompt"] == f"{TABLE_PROMPT}\nHint: Columns (left to right): Pays, 1867, 1876" for e in hinted)
    assert all(e["prompt"] == TABLE_PROMPT for e in bare)


# ---------------------------------------------------------------------------
# 3. Vertex AI code bundling & init_weights_gcs script rendering
# ---------------------------------------------------------------------------


def test_vertex_defaults_and_code_bundle_includes_splits_toml(tmp_path: Path, monkeypatch):
    # Defaults are env-driven (empty when DIGA_GCP_PROJECT / DIGA_GCS_BUCKET are unset)
    monkeypatch.delenv("DIGA_GCP_PROJECT", raising=False)
    monkeypatch.delenv("DIGA_GCS_BUCKET", raising=False)
    monkeypatch.setattr(vertex, "DEFAULT_PROJECT", "")
    monkeypatch.setattr(vertex, "DEFAULT_BUCKET", "")
    assert isinstance(DEFAULT_PROJECT, str)
    assert isinstance(DEFAULT_BUCKET, str)

    repo_root = Path(__file__).resolve().parents[1]
    with pytest.raises(ValueError, match="DIGA_GCS_BUCKET"):
        upload_code_bundle(repo_root)
    with pytest.raises(ValueError, match="DIGA_GCS_BUCKET"):
        upload_dataset_tar(tmp_path, "sample")

    real_run = subprocess.run
    uploaded: list[list[str]] = []

    def fake_run(cmd, *args, **kwargs):
        if cmd and cmd[0] == "gcloud":
            uploaded.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0)
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)
    test_bucket = "gs://test-diga-bucket"
    dst = upload_code_bundle(repo_root, bucket=test_bucket)
    assert dst == f"{test_bucket}/code/diga_models_code.tar.gz"
    assert len(uploaded) == 1
    tar_path = Path(uploaded[0][3])
    assert tar_path.exists()
    with tarfile.open(tar_path, "r:gz") as tf:
        names = set(tf.getnames())
    assert "src/diga/models/splits.toml" in names
    assert "src/diga/models/dataset.py" in names
    assert "pyproject.toml" in names


def test_submit_vertex_job_renders_init_weights_rsync_and_extra_tars(monkeypatch):
    test_project = "test-gcp-project"
    test_bucket = "gs://test-diga-bucket"

    monkeypatch.delenv("DIGA_GCP_PROJECT", raising=False)
    monkeypatch.delenv("DIGA_GCS_BUCKET", raising=False)
    monkeypatch.setattr(vertex, "DEFAULT_PROJECT", "")
    monkeypatch.setattr(vertex, "DEFAULT_BUCKET", "")
    with pytest.raises(ValueError, match="DIGA_GCP_PROJECT"):
        submit_vertex_job(
            display_name="diga-cell-v2",
            train_cmd="echo ok",
            data_tar_gcs=f"{test_bucket}/data/cell_crops_v2.tar",
            data_dir_name="cell_crops",
            gcs_out=f"{test_bucket}/runs/diga_cell_v2",
            bucket=test_bucket,
        )
    with pytest.raises(ValueError, match="DIGA_GCS_BUCKET"):
        submit_vertex_job(
            display_name="diga-cell-v2",
            train_cmd="echo ok",
            data_tar_gcs=f"{test_bucket}/data/cell_crops_v2.tar",
            data_dir_name="cell_crops",
            gcs_out=f"{test_bucket}/runs/diga_cell_v2",
            project=test_project,
        )

    captured_cfg: dict = {}
    captured_cmd: list[str] = []

    def fake_check_output(cmd, *args, **kwargs):
        captured_cmd[:] = list(cmd)
        cfg_arg = next(a for a in cmd if a.startswith("--config="))
        cfg_path = Path(cfg_arg.split("=", 1)[1])
        captured_cfg.update(json.loads(cfg_path.read_text()))
        return json.dumps({"name": f"projects/{test_project}/locations/europe-west4/customJobs/12345"})

    monkeypatch.setattr(subprocess, "check_output", fake_check_output)
    monkeypatch.setenv("DIGA_GCP_PROJECT", test_project)
    monkeypatch.setenv("DIGA_GCS_BUCKET", test_bucket)

    job_name = submit_vertex_job(
        display_name="diga-cell-v2",
        train_cmd="python3 -m diga.models.train_cell --data /work/data/cell_crops --out /work/out --init-from /work/init_weights/best.pt --finetune --no-gpu-lock",
        data_tar_gcs=f"{test_bucket}/data/cell_crops_v2.tar",
        data_dir_name="cell_crops",
        gcs_out=f"{test_bucket}/runs/diga_cell_v2",
        init_weights_gcs=f"{test_bucket}/weights/diga_cell",
        extra_data_tars_gcs=[f"{test_bucket}/data/extra_crops.tar.gz"],
        extra_pip="timm rapidfuzz",
    )
    assert job_name.endswith("/12345")
    assert f"--project={test_project}" in captured_cmd
    script = captured_cfg["workerPoolSpecs"][0]["containerSpec"]["args"][0]
    assert "mkdir -p /work/init_weights" in script
    assert f"gsutil -m -q rsync -r {test_bucket}/weights/diga_cell /work/init_weights" in script
    assert f"gsutil -q cp {test_bucket}/data/extra_crops.tar.gz /work/extra_data_0.tar.gz" in script
    assert "tar -xzf /work/extra_data_0.tar.gz -C /work/data" in script
    assert "--init-from /work/init_weights/best.pt" in script

    # Single-file init_weights_gcs URI uses gsutil cp
    file_script = render_vertex_script(
        code_gcs=f"{test_bucket}/code/diga_models_code.tar.gz",
        data_tar_gcs=f"{test_bucket}/data/cell_crops.tar",
        gcs_out=f"{test_bucket}/runs/cell",
        train_cmd="echo ok",
        init_weights_gcs=f"{test_bucket}/weights/diga_cell/best.pt",
    )
    assert f"gsutil -q cp {test_bucket}/weights/diga_cell/best.pt /work/init_weights/" in file_script
    assert "pip install -q \n" not in file_script


# ---------------------------------------------------------------------------
# 4. PyTorch trainer tests (train_cell.py & train_vlm.py — runs in .venv-ml)
# ---------------------------------------------------------------------------


def test_train_cell_cli_args_lr_and_outward_augmentation():
    pytest.importorskip("torch")
    from diga.models.train_cell import _augment_cell_box, build_arg_parser, resolve_lr

    ap = build_arg_parser()
    # Default training LR
    args_def = ap.parse_args(["--data", "/tmp/d", "--out", "/tmp/o"])
    assert args_def.init_from is None
    assert args_def.grad_accum == 1
    assert args_def.finetune is False
    assert args_def.no_gpu_lock is False
    assert resolve_lr(args_def) == (6e-4, pytest.approx(1.8e-4))

    # --finetune with --init-from sets gentle 1e-4 head / 3e-5 backbone LR
    args_ft = ap.parse_args(
        [
            "--data", "/tmp/d",
            "--out", "/tmp/o",
            "--init-from", "/tmp/prev/best.pt",
            "--grad-accum", "4",
            "--finetune",
            "--no-gpu-lock",
            "--gcs-out", "gs://bucket/run",
        ]
    )
    assert args_ft.init_from == Path("/tmp/prev/best.pt")
    assert args_ft.grad_accum == 4
    assert args_ft.finetune is True
    assert args_ft.no_gpu_lock is True
    assert args_ft.gcs_out == "gs://bucket/run"
    assert resolve_lr(args_ft) == (1e-4, pytest.approx(3e-5))

    # Explicit --lr overrides --finetune
    args_ov = ap.parse_args(["--data", "/tmp/d", "--out", "/tmp/o", "--finetune", "--lr", "2e-4"])
    assert resolve_lr(args_ov) == (2e-4, pytest.approx(6e-5))

    # Outward-padding augmentation expands height by 10-35% and width modestly
    arr = np.full((40, 120, 3), 240, dtype=np.uint8)
    arr[12:28, 30:90] = 25
    crop = Image.fromarray(arr)
    rng = random.Random(123)
    expanded_heights = []
    for _ in range(30):
        out = _augment_cell_box(crop, rng=rng, outward_prob=1.0)
        assert out.width > crop.width
        assert int(round(40 * 1.10)) <= out.height <= int(round(40 * 1.35)) + 1
        expanded_heights.append(out.height)
    assert max(expanded_heights) > min(expanded_heights)

    # Default probabilities produce BOTH outward expansions (~25%) and inward crops
    rng2 = random.Random(42)
    n_out, n_in = 0, 0
    for _ in range(200):
        aug = _augment_cell_box(crop, rng=rng2)
        if aug.height > crop.height:
            n_out += 1
        elif aug.height < crop.height or aug.width < crop.width:
            n_in += 1
    assert 25 <= n_out <= 85
    assert n_in >= 60


def test_train_cell_init_from_fallback_and_char_mismatch(tmp_path: Path, monkeypatch):
    torch = pytest.importorskip("torch")
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    from diga.models.cell_ocr import CellTokenizer, DEFAULT_CHARS, DigaCellNet
    from diga.models.train_cell import build_arg_parser, train

    # Build tiny valid dataset under tmp_path/data/{train,val}
    data_dir = tmp_path / "data"
    for split in ("train", "val"):
        img_dir = data_dir / split / "images"
        img_dir.mkdir(parents=True, exist_ok=True)
        recs = []
        for i in range(2):
            im = Image.new("RGB", (60, 24), (242, 240, 235))
            im.save(img_dir / f"c{i}.jpg")
            recs.append(
                {
                    "image": f"images/c{i}.jpg",
                    "text": f"12{i}",
                    "category": "fig",
                    "is_hard": i == 0,
                    "is_key": False,
                }
            )
        (data_dir / split / "manifest.jsonl").write_text(
            "\n".join(json.dumps(r) for r in recs) + "\n"
        )

    tok = CellTokenizer(DEFAULT_CHARS)
    net = DigaCellNet(
        vocab_size=tok.vocab_size,
        backbone_name="convnext_atto",
        d_model=32,
        dec_layers=1,
        nhead=2,
        max_len=76,
        pretrained=False,
        img_h=32,
        img_w=128,
    )
    cfg = {
        "chars": tok.chars,
        "backbone": "convnext_atto",
        "d_model": 32,
        "dec_layers": 1,
        "nhead": 2,
        "max_len": 76,
        "img_h": 32,
        "img_w": 128,
    }
    good_ckpt = tmp_path / "prev_best.pt"
    torch.save({"model": net.state_dict(), "config": cfg}, good_ckpt)

    bad_ckpt = tmp_path / "bad_chars.pt"
    torch.save({"model": net.state_dict(), "config": {**cfg, "chars": "0123456789"}}, bad_ckpt)

    ap = build_arg_parser()
    # 1. Char vocabulary mismatch must raise ValueError immediately
    bad_args = ap.parse_args(
        [
            "--data", str(data_dir),
            "--out", str(tmp_path / "out_bad"),
            "--init-from", str(bad_ckpt),
            "--backbone", "convnext_atto",
            "--d-model", "32",
            "--dec-layers", "1",
            "--nhead", "2",
            "--img-h", "32",
            "--img-w", "128",
            "--epochs", "0",
            "--workers", "0",
            "--no-gpu-lock",
        ]
    )
    with pytest.raises(ValueError, match="chars mismatch"):
        train(bad_args)

    # 2. Valid --init-from with --epochs 0 (no epoch beats seeded best_score) MUST NOT crash and writes calibrated best.pt
    out_ok = tmp_path / "out_ok"
    ok_args = ap.parse_args(
        [
            "--data", str(data_dir),
            "--out", str(out_ok),
            "--init-from", str(good_ckpt),
            "--backbone", "convnext_atto",
            "--d-model", "32",
            "--dec-layers", "1",
            "--nhead", "2",
            "--img-h", "32",
            "--img-w", "128",
            "--epochs", "0",
            "--batch-size", "2",
            "--workers", "0",
            "--finetune",
            "--no-gpu-lock",
        ]
    )
    train(ok_args)
    saved = torch.load(out_ok / "best.pt", map_location="cpu", weights_only=True)
    assert "temperature" in saved
    assert saved["final_val_clean"]["n"] == 2
    assert saved["final_val_phone"]["n"] == 2


def test_train_cell_sample_weights_upweights_non_caret_keys_and_dittos(tmp_path: Path):
    pytest.importorskip("torch")
    from diga.models.cell_ocr import CellTokenizer, DEFAULT_CHARS
    from diga.models.train_cell import _CellCropDataset

    split_dir = tmp_path / "train"
    (split_dir / "images").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (60, 24), (242, 240, 235)).save(split_dir / "images" / "c.jpg")

    recs = [
        {"image": "images/c.jpg", "text": "2) 451", "category": "key", "is_hard": False, "is_key": True, "key_style": "non_caret"},
        {"image": "images/c.jpg", "text": "Totaux §)", "category": "key", "is_hard": False, "is_key": True},
        {"image": "images/c.jpg", "text": "2) 451", "category": "hard", "is_hard": True, "is_key": True, "key_style": "non_caret"},
        {"image": "images/c.jpg", "text": "^1^ 451", "category": "key", "is_hard": False, "is_key": True, "key_style": "caret"},
        {"image": "images/c.jpg", "text": "^1^ 451", "category": "hard", "is_hard": True, "is_key": True, "key_style": "caret"},
        {"image": "images/c.jpg", "text": "»", "category": "dash", "is_hard": False, "is_key": False, "is_ditto": True},
        {"image": "images/c.jpg", "text": "»", "category": "dash", "is_hard": False, "is_key": False},
        {"image": "images/c.jpg", "text": "1 234", "category": "hard", "is_hard": True, "is_key": False},
        {"image": "images/c.jpg", "text": "", "category": "blank", "is_hard": False, "is_key": False},
        {"image": "images/c.jpg", "text": "—", "category": "dash", "is_hard": False, "is_key": False},
        {"image": "images/c.jpg", "text": "1 234", "category": "fig", "is_hard": False, "is_key": False},
        {"image": "images/c.jpg", "text": "France", "category": "label", "is_hard": False, "is_key": False},
    ]
    (split_dir / "manifest.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n")

    ds = _CellCropDataset(split_dir, CellTokenizer(DEFAULT_CHARS), is_train=True)
    assert ds.degrade_prob == 0.70
    assert ds.sample_weights() == [5.0, 5.0, 5.0, 2.5, 3.5, 4.0, 4.0, 3.5, 0.7, 0.7, 1.0, 1.0]


def test_train_vlm_cli_defaults_and_stage2_dense_focus(tmp_path: Path):
    pytest.importorskip("torch")
    from diga.models.train_vlm import _VlmSftDataset, build_arg_parser

    ap = build_arg_parser()
    args = ap.parse_args(
        [
            "--data", "/tmp/vlm",
            "--out", "/tmp/out",
            "--init-from", "/tmp/prev_adapter",
            "--stage2-focus",
            "--focus-books", "tdc-fr-1867-1876-p1,anuario-es-1943",
        ]
    )
    assert args.max_seq_len == 8192
    assert args.max_pixels == 2_200_000
    assert args.init_from == Path("/tmp/prev_adapter")
    assert args.stage2_focus is True
    assert args.focus_books == "tdc-fr-1867-1876-p1,anuario-es-1943"

    # Verify _VlmSftDataset stage2_focus upweights ditto/multiline 3x, dense >=300-cell tables 2x,
    # and purges _blocks_ / running_head / ungrounded tables.
    split_dir = tmp_path / "train"
    (split_dir / "images").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 64), (245, 245, 245)).save(split_dir / "images" / "t.jpg")

    dense_rows = "\n".join(f"R {i*10}-{i*10+8} | L{i} | " + " | ".join(["123"] * 9) for i in range(32))
    small_rows = "\n".join(f"R {i*20}-{i*20+10} | L{i} | 10 | 20" for i in range(5))
    ditto_rows = "R 10-20 | France | 10 | 20\nR 25-35 | Espagne | » | 30\nR 40-50 | Total | 20 | 50"
    multiline_rows = "R 10-20 | Nord\\nSud | 10 | 20\nR 25-35 | Est | 15 | 25\nR 40-50 | Total | 25 | 45"
    recs = [
        # Dense long table (32 rows x 10 cols = 320 cells >= 300) from a non-focus book -> must be upweighted 2x!
        {
            "task": "table",
            "slug": "other-book-1900",
            "image": "images/t.jpg",
            "prompt": "Read table",
            "target": "COLS: label[0-200] | " + " | ".join(f"c{i}[{200+i*70}-{260+i*70}]" for i in range(9)) + "\n" + dense_rows,
        },
        # Small table from a custom focus book -> must be upweighted 2x!
        {
            "task": "table",
            "slug": "my-focus-book",
            "image": "images/t.jpg",
            "prompt": "Read table",
            "target": "COLS: label[0-200] | c01[210-400] | c02[410-600]\n" + small_rows,
        },
        # Ditto table -> must be upweighted 3x!
        {
            "task": "table",
            "slug": "ditto-book-1880",
            "has_ditto": True,
            "image": "images/t.jpg",
            "prompt": "Read table",
            "target": "COLS: label[0-200] | c01[210-400] | c02[410-600]\n" + ditto_rows,
        },
        # Multiline cell table -> must be upweighted 3x!
        {
            "task": "table",
            "slug": "multiline-book-1890",
            "has_multiline": True,
            "image": "images/t.jpg",
            "prompt": "Read table",
            "target": "COLS: label[0-200] | c01[210-400] | c02[410-600]\n" + multiline_rows,
        },
        # Layout-block / ungrounded tables -> must be purged!
        {
            "task": "table",
            "slug": "other-book-1900",
            "image": "images/t.jpg",
            "prompt": "Read table",
            "target": "COLS: kind[0-200] | text[210-600]\nR 10-20 | running_head | Foo",
        },
        {
            "task": "table",
            "slug": "purged-blocks-book",
            "has_ditto": True,
            "image": "images/tbl_p0001_blocks_clean_0.jpg",
            "prompt": "Read table",
            "target": "COLS: label[0-200] | c01[210-400] | c02[410-600]\n" + ditto_rows,
        },
        {
            "task": "table",
            "slug": "purged-ungrounded-book",
            "has_ditto": True,
            "image": "images/t.jpg",
            "prompt": "Read table",
            "target": "COLS: label | c01 | c02\n" + ditto_rows,
        },
    ]
    (split_dir / "manifest.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n")

    ds = _VlmSftDataset(split_dir, seed=42, stage2_focus=True, focus_books=["my-focus-book"])
    slugs = [r["slug"] for r in ds.records]
    assert slugs.count("other-book-1900") == 2     # dense >=300-cell table kept + upweighted 2x; running_head purged
    assert slugs.count("my-focus-book") == 2       # custom focus book kept + upweighted 2x
    assert slugs.count("ditto-book-1880") == 3     # ditto table upweighted 3x
    assert slugs.count("multiline-book-1890") == 3 # multiline table upweighted 3x
    assert "purged-blocks-book" not in slugs
    assert "purged-ungrounded-book" not in slugs


def test_train_vlm_spot_mid_epoch_resume_skips_processed_steps_and_restores_state(tmp_path: Path):
    torch = pytest.importorskip("torch")
    from diga.models.train_vlm import (
        _epoch_indices,
        _load_train_state,
        _resolve_resume_target,
        _save_train_state,
    )

    out_dir = tmp_path / "vlm_run"
    (out_dir / "last_adapter").mkdir(parents=True)
    (out_dir / "best_adapter").mkdir(parents=True)
    (out_dir / "last_adapter" / "adapter_model.safetensors").write_bytes(b"last")
    (out_dir / "best_adapter" / "adapter_model.safetensors").write_bytes(b"best")

    # Simulate an initial run that completes 8 samples (step_i 0..7) and 4 optimizer updates before Spot preemption
    p1 = torch.nn.Parameter(torch.ones(4))
    opt1 = torch.optim.AdamW([p1], lr=1e-3)
    sched1 = torch.optim.lr_scheduler.LambdaLR(opt1, lambda u: 0.9 ** u)
    for _ in range(4):
        (p1 * 2.0).sum().backward()
        opt1.step()
        sched1.step()
        opt1.zero_grad()

    n_samples = 20
    full_epoch_1 = _epoch_indices(n_samples, epoch=1, resume_step_i=0)
    processed_before_preempt = full_epoch_1[:8]
    last_step_i = processed_before_preempt[-1][0]
    assert last_step_i == 7

    state_path = out_dir / "train_state.pt"
    saved_history = [{"epoch": 0, "train_loss": None, "val_loss": 0.4321}]
    _save_train_state(
        state_path,
        epoch=1,
        step_i=last_step_i + 1,
        global_update=4,
        optimizer=opt1,
        scheduler=sched1,
        best_val_loss=0.4321,
        history=saved_history,
    )

    # On --resume, must strictly load last_adapter (NOT best_adapter) alongside train_state.pt
    adapter_dir, loaded_state_path = _resolve_resume_target(out_dir, resume=True)
    assert adapter_dir == out_dir / "last_adapter"
    assert loaded_state_path == state_path

    # Restore into fresh optimizer + scheduler
    p2 = torch.nn.Parameter(torch.ones(4))
    opt2 = torch.optim.AdamW([p2], lr=1e-3)
    sched2 = torch.optim.lr_scheduler.LambdaLR(opt2, lambda u: 0.9 ** u)
    restored = _load_train_state(loaded_state_path, opt2, sched2)

    assert restored["start_epoch"] == 1
    assert restored["resume_step_i"] == 8
    assert restored["global_update"] == 4
    assert restored["best_val_loss"] == pytest.approx(0.4321)
    assert restored["history"] == saved_history
    assert sched2.last_epoch == sched1.last_epoch == 4
    assert opt2.param_groups[0]["lr"] == pytest.approx(opt1.param_groups[0]["lr"])

    # Remaining epoch slice skips indices[:8] cleanly with zero overlap and zero dropped samples
    remaining = _epoch_indices(n_samples, epoch=restored["start_epoch"], resume_step_i=restored["resume_step_i"])
    assert len(remaining) == n_samples - 8
    assert remaining[0][0] == 8
    assert [idx for _, idx in processed_before_preempt] + [idx for _, idx in remaining] == [
        idx for _, idx in full_epoch_1
    ]


def test_vlm_reader_read_table_default_max_new_tokens():
    pytest.importorskip("torch")
    from diga.models.vlm_reader import DigaVLM

    sig = inspect.signature(DigaVLM.read_table)
    assert sig.parameters["max_new_tokens"].default == 7200
