"""Zero-cloud, idempotent whole-book deterministic extraction and quality triage.

Runs local layout scanning (DigaLayoutNet with graceful single-table fallback),
concurrent local extraction (DigaSuite tables and local VLM blocks), pinning,
structure proposals, deterministic arithmetic/first-look checks, book check scripts,
and cross-page schema anomaly detection before dispatching agents only where needed.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import contextlib
from dataclasses import asdict, dataclass
import io
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import tomllib
from typing import Any, Callable

from . import (
    argforms,
    blocks,
    checks,
    coverage,
    element,
    firstlook,
    lib,
    lines,
    numfmt,
    pin,
    readers,
    reconcile,
    structure,
    unitprep,
    words,
)
from .models import diga_bridge

DEFAULT_BY = "dig-a book-extract"
BLOCK_REGION_LABELS = frozenset({"heading", "footnote", "paragraph", "figure"})
AUX_ELEMENTS = frozenset({"head", "footnotes", "contents"})
AGREED_VERIFIED_BY = frozenset({
    "both_families_agree",
    "sum_and_cell",
    "row_eq_and_cell",
    "zoom_confirmed_cell",
    "zoom_confirmed_vlm",
    "runner_up_double_sum",
})
TIER_CLEAN = "tier_clean"
TIER_CELLS_ONLY = "tier_cells_only"
TIER_STRUCTURAL = "tier_structural"
ALL_TIERS = (TIER_CLEAN, TIER_CELLS_ONLY, TIER_STRUCTURAL)


@dataclass
class PageLayoutPlan:
    page: int
    page_kind: str
    tables: list[dict[str, Any]]
    has_blocks: bool
    regions_count: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PageLayoutPlan":
        return cls(
            page=int(data["page"]),
            page_kind=str(data.get("page_kind") or "single_table"),
            tables=[dict(t) for t in (data.get("tables") or [])],
            has_blocks=bool(data.get("has_blocks", False)),
            regions_count={str(k): int(v) for k, v in (data.get("regions_count") or {}).items()},
        )


@dataclass
class PageExtractSummary:
    page: int
    tier: str
    elements: list[str]
    n_tables: int
    agreement_rate: float | None
    n_flagged_cells: int
    n_failing_sums: int
    n_open_issues: int
    n_unheld_lines: int
    col_counts: list[int]
    anomalies: list[str]
    wall_s: float
    skipped_existing: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BookExtractReport:
    slug: str
    pages_requested: list[int]
    pages_extracted: int
    pages_skipped: int
    total_wall_s: float
    device: str
    tiers: dict[str, list[int]]
    cross_page_anomalies: list[dict[str, Any]]
    pages: list[PageExtractSummary]

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "pages_requested": list(self.pages_requested),
            "pages_extracted": self.pages_extracted,
            "pages_skipped": self.pages_skipped,
            "total_wall_s": self.total_wall_s,
            "device": self.device,
            "zero_cloud": True,
            "tiers": {k: list(v) for k, v in self.tiers.items()},
            "cross_page_anomalies": list(self.cross_page_anomalies),
            "pages": [p.to_dict() for p in self.pages],
        }


def layout_report_path(slug: str) -> Path:
    return lib.source_dir(slug) / "method" / "book-layout.json"


def extract_report_path(slug: str) -> Path:
    return lib.source_dir(slug) / "method" / "book-extract-report.json"


def default_workers(device: str | None = None) -> int:
    """Return default extraction concurrency: 4 on CUDA, 1 on CPU."""
    dev = device if device is not None else diga_bridge.resolve_device()
    return 4 if str(dev).lower().startswith("cuda") else 1


def resolve_local_table_reader() -> str:
    """Return an active local custom table reader, refusing any cloud fallback."""
    cand = readers.default_reader("table")
    if readers.is_custom(cand):
        return cand
    for fallback in ("diga-suite:4bit", "diga-suite", "diga-vlm:4bit", "diga-vlm"):
        if diga_bridge.is_available(fallback):
            return fallback
    raise lib.DigaError(
        "book-extract requires a local custom reader (diga-suite:4bit or diga-vlm:4bit) "
        "and never falls back to cloud vision; check `dig-a models status`"
    )


def _local_blocks_reader(table_reader: str) -> str:
    return "diga-vlm:4bit" if ":4bit" in table_reader else "diga-vlm"


def select_pages(
    slug: str,
    *,
    pages_spec: str | list[str] | list[int] | None = None,
    canary: int | None = None,
) -> list[int]:
    """Select sorted distinct PDF pages via explicit spec, stratified canary, or full book."""
    src = lib.source(slug)
    pdf_pages = int(src.get("pdf_pages") or 0)
    if pdf_pages < 1:
        raise lib.DigaError(f"source '{slug}' has no pages (pdf_pages={pdf_pages})")
    if pages_spec is not None and canary is not None:
        raise lib.DigaError("pass either --pages or --canary, not both")

    if pages_spec is not None:
        if isinstance(pages_spec, (list, tuple)) and all(isinstance(x, int) and not isinstance(x, bool) for x in pages_spec):
            raw_pages = [int(x) for x in pages_spec]
        else:
            toks = argforms._tokens(pages_spec)
            if not toks:
                raise lib.DigaError("--pages requires at least one page number or range (e.g. 1-20,25)")
            try:
                raw_pages = argforms._page_numbers(toks, False, "--pages")
            except argparse.ArgumentTypeError as exc:
                raise lib.DigaError(f"--pages {exc}") from None
        valid = sorted({p for p in raw_pages if 1 <= p <= pdf_pages})
        if not valid:
            raise lib.DigaError(f"no page in --pages falls within 1..{pdf_pages}")
        return valid

    if canary is not None:
        n = int(canary)
        if n < 1:
            raise lib.DigaError("--canary must be at least 1")
        if pdf_pages <= n:
            return list(range(1, pdf_pages + 1))
        lo = max(2, int(0.05 * pdf_pages))
        hi = max(lo, int(0.95 * pdf_pages))
        if hi >= pdf_pages and pdf_pages > 2:
            hi = pdf_pages - 1
        if (hi - lo + 1) < n:
            lo, hi = 1, pdf_pages
        if n == 1:
            return [(lo + hi) // 2]
        picked: list[int] = []
        seen: set[int] = set()
        for idx in range(n):
            val = int(round(lo + idx * (hi - lo) / (n - 1)))
            val = max(lo, min(hi, val))
            if val not in seen:
                seen.add(val)
                picked.append(val)
        if len(picked) < n:
            for cand in range(lo, hi + 1):
                if cand not in seen:
                    seen.add(cand)
                    picked.append(cand)
                    if len(picked) == n:
                        break
        return sorted(picked)

    return list(range(1, pdf_pages + 1))


def existing_live_elements(slug: str, page: int) -> list[element.Element]:
    """Return non-retired elements with a base reading on one PDF page."""
    out: list[element.Element] = []
    for el in element.all_elements(slug, pages={page}):
        st = el.state()
        if not st.get("retired") and st.get("base"):
            out.append(el)
    out.sort(key=lambda e: e.ref.element)
    return out


def _single_table_name(slug: str, page: int) -> str:
    used_retired = {
        e.ref.element
        for e in element.all_elements(slug, pages={page}, retired=True)
        if e.state().get("retired")
    }
    if "table" not in used_retired:
        return "table"
    n = 1
    while f"t{n:02d}" in used_retired:
        n += 1
    return f"t{n:02d}"


def _book_multi_table_names(
    slug: str,
    page: int,
    table_regs: list[dict],
    target_pages: set[int],
) -> list[tuple[str, dict]]:
    """Assign deterministic reading-order element names for a page layout, avoiding only retired names."""
    retired = {
        e.ref.element
        for e in element.all_elements(slug, pages={page}, retired=True)
        if e.state().get("retired")
    }
    if (
        len(table_regs) == 2
        and unitprep._are_side_by_side(table_regs[0]["box"], table_regs[1]["box"])
        and unitprep._book_uses_left_right(slug, target_pages)
        and "left" not in retired
        and "right" not in retired
    ):
        return [("left", table_regs[0]), ("right", table_regs[1])]
    n = 1
    out: list[tuple[str, dict]] = []
    for reg in table_regs:
        nm = f"t{n:02d}"
        while nm in retired:
            n += 1
            nm = f"t{n:02d}"
        retired.add(nm)
        out.append((nm, reg))
        n += 1
    return out


def _fallback_plan(slug: str, page: int) -> PageLayoutPlan:
    return PageLayoutPlan(
        page=page,
        page_kind="single_table",
        tables=[{"element": _single_table_name(slug, page), "box": None, "score": None}],
        has_blocks=False,
        regions_count={},
    )


def _load_saved_layout_plans(slug: str) -> dict[int, PageLayoutPlan]:
    data = lib.read_json(layout_report_path(slug))
    if not isinstance(data, dict):
        return {}
    raw_pages = data.get("pages")
    out: dict[int, PageLayoutPlan] = {}
    if isinstance(raw_pages, dict):
        for k, v in raw_pages.items():
            if isinstance(v, dict):
                try:
                    plan = PageLayoutPlan.from_dict({"page": int(k), **v})
                    out[plan.page] = plan
                except (TypeError, ValueError, KeyError):
                    continue
    elif isinstance(raw_pages, list):
        for v in raw_pages:
            if isinstance(v, dict) and "page" in v:
                try:
                    plan = PageLayoutPlan.from_dict(v)
                    out[plan.page] = plan
                except (TypeError, ValueError, KeyError):
                    continue
    return out


def scan_book_layout(
    slug: str,
    pages: list[int],
    *,
    no_layout: bool = False,
    dry_run: bool = False,
    dpi: int = 150,
    say: Callable[[str], Any] | None = None,
) -> dict[int, PageLayoutPlan]:
    """Run Stage 1 layout scan with DigaLayoutNet or single-table fallback when unavailable."""
    use_layout = (not no_layout) and bool(diga_bridge.layout_available())
    plans: dict[int, PageLayoutPlan] = {}
    target_set = set(pages)
    model_used = "diga-layout" if use_layout else "fallback-single-table"

    for p in pages:
        if not use_layout:
            plans[p] = _fallback_plan(slug, p)
            continue
        try:
            res = diga_bridge.detect_layout(slug, p, dpi=dpi)
        except Exception as exc:          # noqa: BLE001
            if say:
                say(f"  layout p{p}: failed ({exc}); falling back to single-table candidate")
            plans[p] = _fallback_plan(slug, p)
            continue
        if not isinstance(res, dict) or "error" in res:
            plans[p] = _fallback_plan(slug, p)
            continue
        if not dry_run:
            try:
                if words.load_layout(slug, p) is None:
                    words.save_layout_result(
                        slug,
                        p,
                        res,
                        model=str(res.get("model") or "diga-layout"),
                        dpi=dpi,
                        device="gpu" if diga_bridge.resolve_device().startswith("cuda") else "cpu",
                        runtime="diga-layout",
                    )
            except Exception:          # noqa: BLE001
                pass

        regions = res.get("regions") or []
        counts: dict[str, int] = {}
        for r in regions:
            lbl = str(r.get("label") or "").strip().lower()
            if lbl:
                counts[lbl] = counts.get(lbl, 0) + 1
        table_regs = unitprep._filter_and_sort_tables(regions, min_score=0.45, min_area_frac=0.02)
        n_block_regions = sum(counts.get(lbl, 0) for lbl in BLOCK_REGION_LABELS)
        n_lines = len(res.get("lines") or [])

        if len(table_regs) >= 2:
            named = _book_multi_table_names(slug, p, table_regs, target_set)
            peer_boxes = [r["box"] for r in table_regs]
            tables = [
                {
                    "element": nm,
                    "box": unitprep._pad_multi_table_box(reg["box"], peer_boxes, pad=15.0),
                    "score": round(float(reg["score"]), 4),
                }
                for nm, reg in named
            ]
            plans[p] = PageLayoutPlan(
                page=p,
                page_kind="multi_table",
                tables=tables,
                has_blocks=n_block_regions > 0,
                regions_count=counts,
            )
        elif len(table_regs) == 1:
            reg = table_regs[0]
            plans[p] = PageLayoutPlan(
                page=p,
                page_kind="single_table",
                tables=[
                    {
                        "element": _single_table_name(slug, p),
                        "box": None,
                        "layout_box": unitprep._pad_box(reg["box"], pad=15.0),
                        "score": round(float(reg["score"]), 4),
                    }
                ],
                has_blocks=n_block_regions > 0,
                regions_count=counts,
            )
        else:
            is_prose = n_block_regions > 0 or n_lines >= 2
            plans[p] = PageLayoutPlan(
                page=p,
                page_kind="prose_only" if is_prose else "empty",
                tables=[],
                has_blocks=is_prose,
                regions_count=counts,
            )

    if not dry_run and pages:
        lpath = layout_report_path(slug)
        existing = lib.read_json(lpath)
        merged_pages: dict[str, Any] = {}
        if isinstance(existing, dict) and isinstance(existing.get("pages"), dict):
            merged_pages.update(existing["pages"])
        for p, plan in sorted(plans.items()):
            merged_pages[str(p)] = plan.to_dict()
        lib.write_json(
            lpath,
            {
                "slug": lib.source(slug)["slug"],
                "model": model_used,
                "updated_at": lib.now(),
                "pages": merged_pages,
            },
        )
    return plans


def _default_book_hint(slug: str) -> str | None:
    sdir = lib.source_dir(slug)
    hints = sorted(sdir.glob("hint*.txt"))
    if len(hints) == 1:
        txt = hints[0].read_text(encoding="utf-8", errors="replace").strip()
        return txt or None
    return None


def _pin_page_elements(slug: str, page: int, by: str) -> list[str]:
    """Pin live elements on a page sequentially using reading boxes or cached word boxes."""
    errs: list[str] = []
    els = existing_live_elements(slug, page)
    els.sort(key=lambda e: (1 if e.ref.element in ("build", "text") or e.state().get("blocks") else 0, e.ref.element))
    has_words = words.load_words(slug, page) is not None
    for el in els:
        st = el.state()
        if not st.get("rows") or not st.get("base"):
            continue
        side = pin.load(el, st)
        if side is not None and not side.get("stale"):
            continue
        try:
            if st["kind"] == "table" and not pin.text_like(el, st):
                ev = pin.reading_evidence(el, st)
                if ev["has_cell_boxes"] and (ev["boxes_reliable"] or not has_words):
                    pin.pin_from_reading(el, by=by, st=st)
                elif has_words:
                    pin.pin_element(el, by=by)
                elif ev["has_cell_boxes"]:
                    pin.pin_from_reading(el, by=by, st=st)
            elif has_words:
                if pin.text_like(el, st):
                    pin.pin_text(el, by=by)
                else:
                    lines.pin_lines(el, by=by)
        except Exception as exc:          # noqa: BLE001
            errs.append(f"pin_error:{el.ref.element}:{type(exc).__name__}")
    return errs


def _propose_page_structures(slug: str, page: int, use_vlm: bool) -> tuple[list[str], list[str]]:
    """Generate and cache structure proposals for unheaded multi-column tables on a page."""
    written: list[str] = []
    errs: list[str] = []
    prop_dir = lib.cache_dir(slug) / "book_extract" / "structure"
    for el in existing_live_elements(slug, page):
        st = el.state()
        if (
            st.get("kind") != "table"
            or el.ref.element in AUX_ELEMENTS
            or pin.text_like(el, st)
            or not st.get("rows")
            or len(st.get("columns") or []) <= 1
            or st.get("header")
            or st.get("no_header")
        ):
            continue
        try:
            side = pin.load(el, st)
            prop_lines = structure.propose(el, st, side, use_vlm=use_vlm)
            if prop_lines:
                prop_dir.mkdir(parents=True, exist_ok=True)
                out_path = prop_dir / f"p{page:04d}_{el.ref.element}.txt"
                out_path.write_text("\n".join(prop_lines) + "\n", encoding="utf-8")
                written.append(str(out_path))
        except Exception as exc:          # noqa: BLE001
            errs.append(f"structure_error:{el.ref.element}:{type(exc).__name__}")
    return written, errs


def _run_table_checks_and_first_look(
    slug: str,
    page: int,
    table_reader: str,
    by: str,
    server_live: bool,
) -> list[str]:
    """Run deterministic arithmetic checks, zero-edit reconcile stands, and local first-look."""
    from . import aligned, cli

    errs: list[str] = []
    tables = [
        el
        for el in existing_live_elements(slug, page)
        if el.state().get("kind") == "table"
        and el.ref.element not in AUX_ELEMENTS
        and not pin.text_like(el, el.state())
    ]
    if not tables:
        return errs

    for el in tables:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                cli.cmd_check(argparse.Namespace(ref=str(el.ref), by=by, dry_run=False))
        except Exception as exc:          # noqa: BLE001
            errs.append(f"check_error:{el.ref.element}:{type(exc).__name__}")

    for el in tables:
        try:
            st = el.state()
            if not st.get("rows"):
                continue
            plan = reconcile.plan(el, st)
            stands = [x for x in (plan.get("stands") or []) if x.get("act") in ("close", "restore")]
            for item in stands:
                try:
                    cli._settle_one(el, item, by)
                except lib.DigaError:
                    pass
            if stands:
                aligned._CELLS.clear()
        except Exception as exc:          # noqa: BLE001
            errs.append(f"reconcile_error:{el.ref.element}:{type(exc).__name__}")

    fl_tables = []
    for el in tables:
        ev = pin.reading_evidence(el, el.state())
        if ev.get("boxes_reliable") is False or len(ev.get("disagreements") or []) > 80:
            continue
        fl_tables.append(el)

    if fl_tables:
        try:
            firstlook.run_many(fl_tables, by, provider=table_reader, readers=server_live)
        except Exception as exc:          # noqa: BLE001
            errs.append(f"first_look_error:{type(exc).__name__}")
    return errs


def _run_book_check_scripts(slug: str, page: int) -> list[str]:
    """Run the book's harness check commands or check_*.py scripts on one page."""
    sdir = lib.source_dir(slug)
    els = existing_live_elements(slug, page)
    if not els:
        return []
    anomalies: list[str] = []
    cwd = lib.home().parent
    env = {**os.environ, "DIGA_HOME": str(lib.home())}

    htoml = sdir / "harness.toml"
    harness_cmds: list[str] = []
    if htoml.is_file():
        try:
            cfg = tomllib.loads(htoml.read_text(encoding="utf-8"))
            harness_cmds = [str(c) for c in ((cfg.get("done") or {}).get("checks") or []) if str(c).strip()]
        except Exception:          # noqa: BLE001
            harness_cmds = []

    if harness_cmds:
        names = sorted({e.ref.element for e in els})
        refs = " ".join(str(e.ref) for e in els if e.ref.element not in ("head", "footnotes", "text", "contents"))
        for idx, tmpl in enumerate(harness_cmds, 1):
            try:
                cmd = tmpl.format(
                    slug=slug,
                    first=page,
                    last=page,
                    name=f"p{page}",
                    pages=str(page),
                    elements=" ".join(names),
                    refs=refs,
                )
                done = subprocess.run(
                    cmd,
                    shell=True,
                    capture_output=True,
                    text=True,
                    cwd=cwd,
                    env=env,
                    timeout=60,
                )
                if done.returncode != 0:
                    anomalies.append(f"book_check_failed:harness_{idx}")
            except Exception as exc:          # noqa: BLE001
                anomalies.append(f"book_check_error:harness_{idx}:{type(exc).__name__}")
        return anomalies

    for script in sorted(sdir.glob("check_*.py")):
        try:
            done = subprocess.run(
                [sys.executable, str(script), str(page)],
                capture_output=True,
                text=True,
                cwd=cwd,
                env=env,
                timeout=60,
            )
            if done.returncode != 0:
                anomalies.append(f"book_check_failed:{script.name}")
        except Exception as exc:          # noqa: BLE001
            anomalies.append(f"book_check_error:{script.name}:{type(exc).__name__}")
    return anomalies


def extract_pages_deterministic(
    slug: str,
    pages: list[int],
    layout_plans: dict[int, PageLayoutPlan],
    *,
    workers: int | None = None,
    force: bool = False,
    skip_blocks: bool = False,
    skip_structure: bool = False,
    by: str = DEFAULT_BY,
    say: Callable[[str], Any] | None = None,
) -> dict[int, dict[str, Any]]:
    """Run Stage 2 concurrent local table extraction, blocks, pin, structure, and checks."""
    eff_workers = max(1, int(workers)) if workers is not None else default_workers()
    meta: dict[int, dict[str, Any]] = {}
    todo_pages: list[int] = []
    for p in pages:
        if not force and existing_live_elements(slug, p):
            meta[p] = {
                "wall_s": 0.0,
                "extracted": False,
                "skipped_existing": True,
                "anomalies": [],
                "structure_proposals": [],
            }
        else:
            meta[p] = {
                "wall_s": 0.0,
                "extracted": True,
                "skipped_existing": False,
                "anomalies": [],
                "structure_proposals": [],
            }
            todo_pages.append(p)

    if not todo_pages:
        return meta

    table_reader = resolve_local_table_reader()
    if not readers.is_custom(table_reader):
        raise lib.DigaError(f"refusing non-local reader '{table_reader}' in zero-cloud book-extract")
    blocks_reader = _local_blocks_reader(table_reader)
    server_live = bool(diga_bridge._vlm_server_live())
    book_hint = _default_book_hint(slug)

    table_jobs: list[tuple[int, str, list[float] | None]] = []
    for p in todo_pages:
        plan = layout_plans.get(p) or _fallback_plan(slug, p)
        for tbl in plan.tables:
            el_name = str(tbl.get("element") or "table")
            raw_box = tbl.get("box")
            box = [float(v) for v in raw_box] if isinstance(raw_box, (list, tuple)) and len(raw_box) == 4 else None
            table_jobs.append((p, el_name, box))

    meta_lock = threading.Lock()

    def _run_table_job(page: int, el_name: str, box: list[float] | None) -> None:
        t_start = time.monotonic()
        try:
            cols, rows, method, note = diga_bridge.read_element(
                table_reader,
                slug,
                page,
                "table",
                box=box,
                hint=book_hint,
            )
            el = element.Element(lib.Ref(slug, page, el_name))
            existed = el.exists() and not el.state().get("retired")
            prev_base = el.state().get("base") if existed else None
            rd = el.add_reading("table", cols, rows, method, by, box=box, notes=note)
            if existed and force and prev_base and rd.get("id") != prev_base:
                el.adopt(rd["id"], "book-extract --force", by)
        except Exception as exc:          # noqa: BLE001
            with meta_lock:
                meta[page]["anomalies"].append(f"read_error:{el_name}:{type(exc).__name__}")
            if say:
                say(f"  p{page}/{el_name}: table read failed ({exc})")
        finally:
            dt = time.monotonic() - t_start
            with meta_lock:
                meta[page]["wall_s"] = round(meta[page]["wall_s"] + dt, 3)

    block_pages: list[int] = []
    if not skip_blocks and server_live:
        for p in todo_pages:
            plan = layout_plans.get(p) or _fallback_plan(slug, p)
            if plan.page_kind == "prose_only" or plan.has_blocks:
                blk_el = element.Element(lib.Ref(slug, p, "text"))
                if force or not (blk_el.exists() and not blk_el.state().get("retired")):
                    block_pages.append(p)

    def _run_block_job(page: int) -> None:
        t_start = time.monotonic()
        try:
            got = blocks.read(blocks_reader, slug, page, box=None, hint=None, own="text")
            adopt_why = "book-extract --force" if force else None
            blocks.store(slug, page, "text", got, by, box=None, adopt=adopt_why)
        except Exception as exc:          # noqa: BLE001
            with meta_lock:
                meta[page]["anomalies"].append(f"blocks_error:{type(exc).__name__}")
            if say:
                say(f"  p{page}/text: blocks read failed ({exc})")
        finally:
            dt = time.monotonic() - t_start
            with meta_lock:
                meta[page]["wall_s"] = round(meta[page]["wall_s"] + dt, 3)

    total_vlm_jobs = len(table_jobs) + len(block_pages)
    if total_vlm_jobs:
        if table_jobs and say:
            say(f"extracting {len(table_jobs)} table job(s) across {len(todo_pages)} page(s) with {table_reader} (workers={eff_workers})")
        if block_pages and say:
            say(f"extracting local blocks on {len(block_pages)} page(s) with {blocks_reader}")
        pool_workers = min(eff_workers, total_vlm_jobs)
        with cf.ThreadPoolExecutor(max_workers=pool_workers, thread_name_prefix="diga-extract") as ex:
            futs = [ex.submit(_run_table_job, p, nm, box) for p, nm, box in table_jobs]
            futs.extend(ex.submit(_run_block_job, p) for p in block_pages)
            for fut in futs:
                fut.result()

    try:
        for p in todo_pages:
            t_post = time.monotonic()
            meta[p]["anomalies"].extend(_pin_page_elements(slug, p, by))
            meta[p]["wall_s"] = round(meta[p]["wall_s"] + (time.monotonic() - t_post), 3)

        if not skip_structure and todo_pages:
            def _run_struct_job(page: int) -> None:
                t_s = time.monotonic()
                written, s_errs = _propose_page_structures(slug, page, use_vlm=server_live)
                dt_s = time.monotonic() - t_s
                with meta_lock:
                    meta[page]["structure_proposals"].extend(written)
                    meta[page]["anomalies"].extend(s_errs)
                    meta[page]["wall_s"] = round(meta[page]["wall_s"] + dt_s, 3)

            struct_workers = min(eff_workers, len(todo_pages)) if server_live else 1
            if struct_workers > 1:
                with cf.ThreadPoolExecutor(max_workers=struct_workers, thread_name_prefix="diga-struct") as ex:
                    for fut in [ex.submit(_run_struct_job, p) for p in todo_pages]:
                        fut.result()
            else:
                for p in todo_pages:
                    _run_struct_job(p)

        for p in todo_pages:
            t_chk = time.monotonic()
            meta[p]["anomalies"].extend(
                _run_table_checks_and_first_look(slug, p, table_reader, by, server_live)
            )
            meta[p]["anomalies"].extend(_run_book_check_scripts(slug, p))
            meta[p]["wall_s"] = round(meta[p]["wall_s"] + (time.monotonic() - t_chk), 3)
    finally:
        pin.close_reader()

    return meta


def classify_page_tier(
    *,
    n_tables: int,
    agreement_rate: float | None,
    n_flagged_cells: int,
    n_failing_sums: int,
    n_open_issues: int,
    n_unheld_lines: int,
    anomalies: list[str],
) -> str:
    """Classify one page into tier_clean, tier_cells_only, or tier_structural."""
    if (
        not anomalies
        and n_failing_sums == 0
        and n_flagged_cells == 0
        and n_unheld_lines <= 2
        and n_open_issues == 0
        and (agreement_rate is None or agreement_rate >= 0.90)
    ):
        return TIER_CLEAN
    issue_load = n_flagged_cells + n_failing_sums + n_open_issues
    if (
        n_tables >= 1
        and not anomalies
        and (agreement_rate is None or agreement_rate >= 0.70)
        and 1 <= issue_load <= 12
    ):
        return TIER_CELLS_ONLY
    return TIER_STRUCTURAL


def detect_cross_page_anomalies(pages: list[PageExtractSummary]) -> list[dict[str, Any]]:
    """Detect schema_col_drift across consecutive pages (P-1, P, P+1) and update page anomalies."""
    by_page = {s.page: s for s in pages}
    anomalies: list[dict[str, Any]] = []
    for s in sorted(pages, key=lambda x: x.page):
        prev_s = by_page.get(s.page - 1)
        next_s = by_page.get(s.page + 1)
        if prev_s is None or next_s is None:
            continue
        if not s.col_counts or not prev_s.col_counts or not next_s.col_counts:
            continue
        if prev_s.col_counts == next_s.col_counts and s.col_counts != prev_s.col_counts:
            if "schema_col_drift" not in s.anomalies:
                s.anomalies.append("schema_col_drift")
            anomalies.append(
                {
                    "kind": "schema_col_drift",
                    "page": s.page,
                    "prev_page": prev_s.page,
                    "next_page": next_s.page,
                    "col_counts": list(s.col_counts),
                    "neighbor_col_counts": list(prev_s.col_counts),
                    "message": (
                        f"p{s.page} table column count {s.col_counts} differs from both "
                        f"p{prev_s.page} and p{next_s.page} ({prev_s.col_counts})"
                    ),
                }
            )
    return anomalies


def _cached_cell_check(slug: str, el: element.Element, st: dict[str, Any]) -> dict[str, Any] | None:
    path = lib.cache_dir(slug) / "diga_cell" / f"p{int(el.ref.page):04d}_{el.ref.element}.json"
    data = lib.read_json(path)
    if not isinstance(data, dict):
        return None
    key = data.get("key") if isinstance(data.get("key"), dict) else {}
    cached_ver = key.get("version") if "version" in key else data.get("version")
    try:
        if cached_ver is not None and st.get("version") is not None and int(cached_ver) != int(st["version"]):
            return None
    except (TypeError, ValueError):
        return None
    res = data.get("result") if isinstance(data.get("result"), dict) else data
    return res if isinstance(res, dict) else None


def _unresolved_failing_sums(slug: str, el: element.Element, st: dict[str, Any]) -> int:
    try:
        fmt = numfmt.of(slug, el.ref)
        tol = (lib.source(slug) or {}).get("sum_tolerance")
        rels = checks.table_sums(st, fmt, tol)
    except Exception:          # noqa: BLE001
        return 0
    resolved_cells: set[tuple[str, str]] = set()
    for iss in (st.get("issues") or {}).values():
        r, c = iss.get("row"), iss.get("col")
        if not (r and c):
            continue
        if not iss.get("open") and iss.get("outcome") in ("misprint kept", "false alarm", "closes now", "corrected"):
            resolved_cells.add((r, c))
        elif firstlook.noted(st, iss):
            resolved_cells.add((r, c))
    bad_cells: set[tuple[str, str]] = set()
    for rel in rels:
        for b in rel.get("bad") or []:
            r, c = b.get("row"), b.get("col")
            if r and c and (r, c) not in resolved_cells:
                bad_cells.add((r, c))
    return len(bad_cells)


def _page_metrics(
    slug: str,
    page: int,
    *,
    plan: PageLayoutPlan | None,
    meta: dict[str, Any],
    skipped_existing: bool,
) -> PageExtractSummary:
    live_els = existing_live_elements(slug, page)
    elem_names = [e.ref.element for e in live_els]
    tables: list[tuple[element.Element, dict[str, Any]]] = []
    for el in live_els:
        st = el.state()
        if st.get("kind") == "table" and el.ref.element not in AUX_ELEMENTS and not pin.text_like(el, st):
            tables.append((el, st))

    col_counts = [len(st.get("columns") or []) for _el, st in tables]
    n_tables = len(tables)

    total_checked = 0
    total_agreed = 0
    flagged_cells: set[tuple[str, str, str]] = set()
    n_failing_sums = 0
    anomalies = list(dict.fromkeys(meta.get("anomalies") or []))

    for el, st in tables:
        if not st.get("rows"):
            if "empty_table" not in anomalies:
                anomalies.append("empty_table")
        n_failing_sums += _unresolved_failing_sums(slug, el, st)
        ev = pin.reading_evidence(el, st)
        vb = ev["verified_by"]
        checked_items = [
            (rc, how)
            for rc, how in vb.items()
            if how and how not in ("vlm_only", "margin_key_vlm")
        ]
        if checked_items:
            total_checked += len(checked_items)
            total_agreed += sum(1 for _rc, how in checked_items if how in AGREED_VERIFIED_BY)
        else:
            cached = _cached_cell_check(slug, el, st)
            if cached and int(cached.get("n_checked") or 0) > 0:
                total_checked += int(cached["n_checked"])
                total_agreed += int(cached.get("n_agree") or 0)
                for d in cached.get("disagreements") or []:
                    r, c = d.get("row"), d.get("col")
                    if r and c:
                        flagged_cells.add((el.ref.element, str(r), str(c)))

        for d in ev["disagreements"]:
            how = str(d.get("how") or "")
            if how in AGREED_VERIFIED_BY:
                continue
            r, c = d.get("row_id"), d.get("col_id")
            if r and c and r in (st.get("rows") or {}) and c in (st["rows"].get(r) or {}):
                val = str(((st.get("rows") or {}).get(r) or {}).get(c) or "").strip()
                cell_txt = str(d.get("cell") or "").strip()
                if not (numfmt.is_figure(val) or numfmt.is_figure(cell_txt)):
                    continue
                if float(d.get("cell_conf") or 0.0) >= 0.70 or (how == "disputed_kept_vlm" and cell_txt):
                    flagged_cells.add((el.ref.element, r, c))
        for (r, c), conf in ev["confidence"].items():
            if conf >= 0.75:
                continue
            val = str(((st.get("rows") or {}).get(r) or {}).get(c) or "").strip()
            if val and numfmt.is_figure(val):
                flagged_cells.add((el.ref.element, r, c))
        if not checked_items:
            side = pin.load(el, st)
            if side and not side.get("stale"):
                for cell in side.get("cells") or []:
                    if cell.get("status") != "differs":
                        continue
                    r, c = cell.get("row"), cell.get("col")
                    if r and c and not firstlook.looked(st, row=r, col=c):
                        flagged_cells.add((el.ref.element, r, c))

    agreement_rate = round(total_agreed / total_checked, 4) if total_checked > 0 else None
    n_open_issues = sum(len(el.open_issues()) for el in live_els)

    n_unheld_lines = 0
    try:
        cov = coverage.page_cached(slug, page, run_ocr=False)
        if cov.get("available"):
            unheld, _done = coverage.answered(slug, cov)
            n_unheld_lines = len(unheld)
    except Exception:          # noqa: BLE001
        n_unheld_lines = 0

    if n_tables == 0:
        if plan is not None and plan.page_kind == "empty":
            pass
        elif plan is not None and plan.page_kind == "prose_only":
            if "prose_only" not in anomalies:
                anomalies.append("prose_only")
        elif live_els:
            if "prose_only" not in anomalies:
                anomalies.append("prose_only")
        else:
            if "missing_expected_table" not in anomalies:
                anomalies.append("missing_expected_table")

    tier = classify_page_tier(
        n_tables=n_tables,
        agreement_rate=agreement_rate,
        n_flagged_cells=len(flagged_cells),
        n_failing_sums=n_failing_sums,
        n_open_issues=n_open_issues,
        n_unheld_lines=n_unheld_lines,
        anomalies=anomalies,
    )
    return PageExtractSummary(
        page=page,
        tier=tier,
        elements=elem_names,
        n_tables=n_tables,
        agreement_rate=agreement_rate,
        n_flagged_cells=len(flagged_cells),
        n_failing_sums=n_failing_sums,
        n_open_issues=n_open_issues,
        n_unheld_lines=n_unheld_lines,
        col_counts=col_counts,
        anomalies=anomalies,
        wall_s=round(float(meta.get("wall_s") or 0.0), 3),
        skipped_existing=skipped_existing,
    )


def build_book_report(
    slug: str,
    pages_requested: list[int],
    *,
    layout_plans: dict[int, PageLayoutPlan] | None = None,
    extract_meta: dict[int, dict[str, Any]] | None = None,
    skipped_pages: set[int] | None = None,
    total_wall_s: float = 0.0,
    device: str | None = None,
    write_report: bool = True,
) -> BookExtractReport:
    """Inspect target pages, run cross-page anomaly checks, classify tiers, and write report."""
    canonical_slug = lib.source(slug)["slug"]
    dev = device if device is not None else diga_bridge.resolve_device()
    plans = layout_plans if layout_plans is not None else _load_saved_layout_plans(canonical_slug)
    meta_map = extract_meta or {}
    skipped_set = set(skipped_pages or ())

    summaries: list[PageExtractSummary] = []
    for p in pages_requested:
        m = meta_map.get(p) or {}
        is_skipped = bool(m.get("skipped_existing")) or (p in skipped_set and not m.get("extracted"))
        summaries.append(
            _page_metrics(
                canonical_slug,
                p,
                plan=plans.get(p),
                meta=m,
                skipped_existing=is_skipped,
            )
        )

    cross_anomalies = detect_cross_page_anomalies(summaries)
    if cross_anomalies:
        for s in summaries:
            s.tier = classify_page_tier(
                n_tables=s.n_tables,
                agreement_rate=s.agreement_rate,
                n_flagged_cells=s.n_flagged_cells,
                n_failing_sums=s.n_failing_sums,
                n_open_issues=s.n_open_issues,
                n_unheld_lines=s.n_unheld_lines,
                anomalies=s.anomalies,
            )

    tiers: dict[str, list[int]] = {t: [] for t in ALL_TIERS}
    for s in summaries:
        tiers.setdefault(s.tier, []).append(s.page)

    pages_extracted = sum(1 for p in pages_requested if bool((meta_map.get(p) or {}).get("extracted")))
    pages_skipped = sum(1 for s in summaries if s.skipped_existing)

    report = BookExtractReport(
        slug=canonical_slug,
        pages_requested=list(pages_requested),
        pages_extracted=pages_extracted,
        pages_skipped=pages_skipped,
        total_wall_s=round(float(total_wall_s), 3),
        device=dev,
        tiers=tiers,
        cross_page_anomalies=cross_anomalies,
        pages=summaries,
    )
    if write_report:
        lib.write_json(extract_report_path(canonical_slug), report.to_dict())
    return report


def _compact_page_ranges(pages: list[int]) -> str:
    if not pages:
        return "-"
    ordered = sorted(set(pages))
    runs: list[tuple[int, int]] = []
    start = prev = ordered[0]
    for p in ordered[1:]:
        if p == prev + 1:
            prev = p
        else:
            runs.append((start, prev))
            start = prev = p
    runs.append((start, prev))
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def format_report(report: BookExtractReport) -> str:
    """Render a compact human summary table with tier counts, timing, and next commands."""
    n_req = len(report.pages_requested)
    ms_per_page = (report.total_wall_s * 1000.0 / n_req) if n_req else 0.0
    out = [
        f"book-extract {report.slug}: {n_req} page(s) ({report.pages_extracted} extracted, "
        f"{report.pages_skipped} skipped) | device={report.device} | "
        f"wall={report.total_wall_s:.2f}s ({ms_per_page:.0f} ms/page)",
        "cloud_api_cost: $0.00 (100% local, zero cloud calls)",
        "",
        f"{'Tier':<18} {'Count':>5}  Pages",
        f"{'-' * 18} {'-' * 5}  {'-' * 40}",
    ]
    for tier in ALL_TIERS:
        ps = report.tiers.get(tier) or []
        out.append(f"{tier:<18} {len(ps):>5}  {_compact_page_ranges(ps)}")

    if report.cross_page_anomalies:
        out.append("")
        out.append(f"Cross-page anomalies ({len(report.cross_page_anomalies)}):")
        for anom in report.cross_page_anomalies:
            out.append(f"  - [{anom['kind']}] {anom['message']}")

    out.append("")
    out.append("Next suggested commands:")
    if report.tiers.get(TIER_STRUCTURAL):
        p0 = report.tiers[TIER_STRUCTURAL][0]
        out.append(f"  - Inspect structural pages: `dig-a view {report.slug}/p{p0} --cells`")
    if report.tiers.get(TIER_CELLS_ONLY):
        out.append(f"  - Review isolated cell doubts: `dig-a issues {report.slug}`")
    out.append(f"  - Recompute triage report anytime: `dig-a book-extract {report.slug} --report-only`")
    return "\n".join(out)


def format_dry_run(plan: dict[str, Any]) -> str:
    """Render a concise summary for --dry-run."""
    kind_counts: dict[str, int] = {}
    for info in (plan.get("layout_plans") or {}).values():
        k = str(info.get("page_kind") or "unknown")
        kind_counts[k] = kind_counts.get(k, 0) + 1
    kinds_s = ", ".join(f"{k}={v}" for k, v in sorted(kind_counts.items())) or "none"
    out = [
        f"book-extract {plan['slug']} (dry-run): {len(plan['pages_requested'])} requested, "
        f"{len(plan['pages_to_extract'])} to extract, {len(plan['pages_skipped'])} existing skipped",
        f"device={plan['device']} | workers={plan['workers']} | cloud_api_cost: $0.00 (zero cloud calls)",
        f"pages_to_extract: {_compact_page_ranges(plan['pages_to_extract'])}",
        f"pages_skipped   : {_compact_page_ranges(plan['pages_skipped'])}",
        f"layout_kinds    : {kinds_s}",
    ]
    return "\n".join(out)


def run_book_extract(
    slug: str,
    *,
    pages_spec: str | list[str] | list[int] | None = None,
    canary: int | None = None,
    workers: int | None = None,
    force: bool = False,
    skip_blocks: bool = False,
    skip_structure: bool = False,
    no_layout: bool = False,
    report_only: bool = False,
    dry_run: bool = False,
    by: str | None = None,
    say: Callable[[str], Any] | None = None,
) -> BookExtractReport | dict[str, Any]:
    """Orchestrate select_pages -> scan_book_layout -> extract_pages_deterministic -> build_book_report."""
    t0 = time.monotonic()
    canonical_slug = lib.source(slug)["slug"]
    device = diga_bridge.resolve_device()
    eff_workers = max(1, int(workers)) if workers is not None else default_workers(device)
    if workers is not None and int(workers) < 1:
        raise lib.DigaError("--workers must be at least 1")

    pages_requested = select_pages(canonical_slug, pages_spec=pages_spec, canary=canary)
    skipped_pages = {p for p in pages_requested if not force and existing_live_elements(canonical_slug, p)}
    todo_pages = [p for p in pages_requested if p not in skipped_pages]

    if report_only:
        saved_plans = _load_saved_layout_plans(canonical_slug)
        return build_book_report(
            canonical_slug,
            pages_requested,
            layout_plans=saved_plans,
            skipped_pages={p for p in pages_requested if existing_live_elements(canonical_slug, p)},
            total_wall_s=round(time.monotonic() - t0, 3),
            device=device,
            write_report=not dry_run,
        )

    if dry_run:
        plans = scan_book_layout(canonical_slug, todo_pages, no_layout=no_layout, dry_run=True, say=say)
        return {
            "slug": canonical_slug,
            "dry_run": True,
            "zero_cloud": True,
            "device": device,
            "workers": eff_workers,
            "pages_requested": pages_requested,
            "pages_to_extract": todo_pages,
            "pages_skipped": sorted(skipped_pages),
            "layout_plans": {str(p): plans[p].to_dict() for p in sorted(plans)},
        }

    if todo_pages:
        resolve_local_table_reader()

    eff_by = by or os.environ.get("DIGA_BY") or DEFAULT_BY
    saved_plans = _load_saved_layout_plans(canonical_slug)
    new_plans = scan_book_layout(canonical_slug, todo_pages, no_layout=no_layout, dry_run=False, say=say)
    all_plans = {**saved_plans, **new_plans}

    extract_meta = extract_pages_deterministic(
        canonical_slug,
        todo_pages,
        all_plans,
        workers=eff_workers,
        force=force,
        skip_blocks=skip_blocks,
        skip_structure=skip_structure,
        by=eff_by,
        say=say,
    )
    return build_book_report(
        canonical_slug,
        pages_requested,
        layout_plans=all_plans,
        extract_meta=extract_meta,
        skipped_pages=skipped_pages,
        total_wall_s=round(time.monotonic() - t0, 3),
        device=device,
        write_report=True,
    )
