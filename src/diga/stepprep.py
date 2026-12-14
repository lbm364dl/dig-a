"""Mechanical preparation before non-unit runs (review, refresh, step, plan).

Eliminates serial CLI exploration, Turn-1 claim/status reads, and one-by-one image views
by running deterministic, zero-token prep before the agent starts: contact sheets, inline
evidence tables, pre-claimed checklists, zero-agent mechanical refresh fast path, and
book-step/plan pre-surveys.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import time
from pathlib import Path

from . import element, harness as H, items as I, lib, pin, readers, reconcile, refresh as R, unitprep as UP, words

CELL_REF_RX = re.compile(r"\bp(\d+)/([A-Za-z0-9_-]+)/(r\d+)/([A-Za-z0-9_-]+)\b")
PAGE_REF_RX = re.compile(r"\bp(\d+)\b")
REV_SHEET_CELLS = 12


def enabled(cfg: dict | None = None) -> bool:
    env = os.environ.get("DIGA_STEP_PREP", "").strip().lower()
    if env:
        return env not in ("0", "false", "off", "no")
    if cfg is None:
        from . import runner
        cfg = runner.config()
    return bool((cfg.get("step_prep") or {}).get("enabled", True))


def _footnotes_excerpt(slug: str, pages: list[int], max_lines: int = 30) -> list[str]:
    """Inline footnote/note lines on `pages` so reviewers avoid separate `show` turns."""
    out: list[str] = []
    for p in sorted(set(pages)):
        for el in element.all_elements(slug, pages={p}):
            en = el.ref.element.lower()
            if not (en.startswith("foot") or en.startswith("fn") or "note" in en):
                continue
            st = el.state()
            if st.get("retired") or not st.get("base"):
                continue
            rows = st.get("rows") or {}
            cols = [c["id"] for c in (st.get("columns") or [])]
            if not rows:
                continue
            out.append(f"### Footnotes `{el.ref}` ({len(rows)} rows)")
            for rid, cells in list(rows.items())[:max_lines]:
                vals = [str(cells.get(c) or "").strip().replace("\n", " ") for c in cols]
                txt = " | ".join(v[:110] for v in vals if v)
                if txt:
                    out.append(f"- {rid}: {txt}")
                if len(out) >= max_lines + 8:
                    return out
    return out


def _render_batched(run: dict, jobs: list[tuple[str, list[str], Path, list[str] | None]]) -> dict:
    """Run one batched `dig-a do -q` call to render multiple view images."""
    if not jobs:
        return {}
    cmds = [" ".join(shlex.quote(x) for x in argv) for _k, argv, _p, _c in jobs]
    if len(jobs) == 1:
        UP._run_diga(run, jobs[0][1], timeout=120)
    else:
        UP._run_diga(run, ["do", "-q", *(x for c in cmds for x in ("-c", c))], timeout=180)
    out: dict = {"sheets": []}
    for k, _argv, path, cells in jobs:
        if path.is_file():
            out["sheets"].append({"kind": k, "path": str(path), "cells": list(cells) if cells is not None else []})
    return out


# ------------------------------------------------------------------ review prep

def prep_review(run: dict, slug: str, uid: str, L: dict, cfg: dict | None = None) -> dict:
    """Pre-render high-DPI contact sheets and inline cell evidence for a unit review."""
    t0 = time.time()
    if not enabled(cfg):
        return {"enabled": False}
    prep_dir = Path(run["dir"]) / "prep"
    prep_dir.mkdir(parents=True, exist_ok=True)

    # Collect every cell ref from leftovers (cells + reconciled sample) and pages with unheld lines
    cell_refs: list[str] = []
    seen_cells: set[str] = set()
    el_refs: list[str] = []
    seen_els: set[str] = set()
    line_pages: set[int] = set()
    all_pages: set[int] = set()

    def _add_cell(ref_s: str):
        if ref_s not in seen_cells and len(cell_refs) < 96:
            seen_cells.add(ref_s)
            cell_refs.append(ref_s)

    def _add_el(ref_s: str):
        if ref_s not in seen_els and len(el_refs) < 12:
            seen_els.add(ref_s)
            el_refs.append(ref_s)

    buckets = L.get("classes") or L.get("groups") or {}
    for cname, grp in buckets.items():
        for c in grp.get("cells") or []:
            if c.get("page"):
                all_pages.add(int(c["page"]))
            elif c.get("ref"):
                m_pg = re.search(r"/p(\d+)/", str(c["ref"]))
                if m_pg:
                    all_pages.add(int(m_pg.group(1)))
            if c.get("ref") and c.get("row"):
                _add_cell(f"{c['ref']}/{c['row']}/{c['col']}" if c.get("col") else f"{c['ref']}/{c['row']}")
            elif c.get("ref"):
                _add_el(str(c["ref"]))
            elif (cname == "line" or c.get("kind") == "line") and c.get("page"):
                line_pages.add(int(c["page"]))
    for c in L.get("entries") or []:
        if c.get("page"):
            all_pages.add(int(c["page"]))
        if c.get("ref") and c.get("row"):
            _add_cell(f"{c['ref']}/{c['row']}/{c['col']}" if c.get("col") else f"{c['ref']}/{c['row']}")
        elif c.get("ref"):
            _add_el(str(c["ref"]))
        elif c.get("kind") == "line" and c.get("page"):
            line_pages.add(int(c["page"]))

    # Collect reconciled spot-check cells
    from . import timesplit
    unit_pages = timesplit._unit_pages(slug, uid) or sorted(all_pages)
    all_pages.update(unit_pages)
    rec_cells: list[str] = []
    try:
        for x in reconcile.sample(slug, unit_pages):
            if x.get("ref"):
                rec_cells.append(x["ref"])
    except Exception:          # noqa: BLE001
        pass

    # Build batched view jobs
    jobs: list[tuple[str, list[str], Path, list[str] | None]] = []
    for idx in range(0, len(cell_refs), REV_SHEET_CELLS):
        chunk = cell_refs[idx:idx + REV_SHEET_CELLS]
        n = idx // REV_SHEET_CELLS + 1
        p = prep_dir / f"rev_crops_{n}.png"
        jobs.append(("crops", ["view", *chunk, "--dpi", "500", "--out", str(p)], p, chunk))
    for idx in range(0, len(rec_cells), REV_SHEET_CELLS):
        chunk = rec_cells[idx:idx + REV_SHEET_CELLS]
        n = idx // REV_SHEET_CELLS + 1
        p = prep_dir / f"rev_reconciled_{n}.png"
        jobs.append(("reconciled", ["view", *chunk, "--dpi", "450", "--out", str(p)], p, chunk))
    for idx, eref in enumerate(el_refs, 1):
        p = prep_dir / f"rev_el_{idx}.png"
        jobs.append((f"element {eref.split('/', 1)[-1]}", ["view", eref, "--dpi", "200", "--out", str(p)], p, [eref]))
    for pg in sorted(line_pages)[:6]:
        p = prep_dir / f"rev_p{pg}_cells.png"
        jobs.append((f"page_p{pg}", ["view", f"{slug}/p{pg}", "--cells", "--dpi", "110", "--out", str(p)], p, None))
    rendered = _render_batched(run, jobs)

    # Build inline per-cell evidence table (readings, OCR, open issue ids, explain)
    el_cache: dict[str, tuple] = {}
    ev_lines: list[str] = []
    for cref in cell_refs[:60]:
        try:
            ref = lib.Ref.parse(cref)
            ek = f"{ref.slug}/p{ref.page}/{ref.element}"
            if ek not in el_cache:
                el = element.Element(lib.Ref(ref.slug, ref.page, ref.element))
                el_cache[ek] = (el, el.state()) if el.exists() else (None, None)
            el, st = el_cache[ek]
            if not el or not st:
                continue
            val = (st.get("rows") or {}).get(ref.row, {}).get(ref.col, "")
            key = el.keys(st).get((ref.row, ref.col), "")
            rds = el.readings_of_cell(ref.row, ref.col, st)
            rd_s = ", ".join(f"{k}={v!r}" for k, v in list(rds.items())[:5])
            opens = [i for i in el.open_issues() if i.get("row") == ref.row and i.get("col") == ref.col]
            iss_bits = []
            for i in opens[:2]:
                d = i.get("detail") or {}
                said = str(d.get("said") or i.get("decision") or i.get("reason") or "").replace("\n", " ")[:110]
                iss_bits.append(f"{i['id']}[{i.get('found_by')}] {said}")
            short = cref.split("/", 1)[-1]
            ev_lines.append(f"- `{short}` val={val!r}" + (f" key={key!r}" if key else "")
                            + (f" | reads: {rd_s}" if rd_s else "")
                            + (f" | issues: {'; '.join(iss_bits)}" if iss_bits else ""))
        except Exception:          # noqa: BLE001
            continue

    pkt = ["## Pre-prepared review packet (zero-token prep; use these directly)"]
    sheets = rendered.get("sheets") or []
    if sheets:
        pkt.append("### Pre-rendered high-DPI images (Read all relevant sheets in parallel on Turn 1; do not re-run `dig-a view` for them)")
        for sh in sheets:
            if sh["cells"]:
                short_cells = ", ".join(c.split("/", 1)[-1] for c in sh["cells"])
                pkt.append(f"- [{sh['kind']}] `{sh['path']}` ({len(sh['cells'])} cells): {short_cells}")
            else:
                pkt.append(f"- [{sh['kind']}] `{sh['path']}`")
    if ev_lines:
        pkt += ["", "### Cell evidence (stored value, all readings, open issue ids)"] + ev_lines
    fn_lines = _footnotes_excerpt(slug, sorted(all_pages))
    if fn_lines:
        pkt += [""] + fn_lines
    pkt += [
        "",
        "### Fast review workflow",
        "- The book's rules are already embedded above, and all listed leftovers, readings, issue ids, and footnotes are in this packet.",
        "- Start by reading the pre-rendered lossless PNG sheets above in parallel. Still inspect further (`dig-a view`, `dig-a show`, `dig-a crossread`) whenever a cell needs extra zoom or anything near a cell looks suspicious (an unlisted misread, broken sum, shifted line, or page-wide pattern).",
        "- Batch ready settlements in ONE stdin command: `.venv/bin/dig-a do -q <<'EOF' ... EOF` (one command per line, no leading `dig-a`; review runs allow `confirm`, `decide`, `fix`, `key`, `pin`, `refs`, `check`, `first-look`, `hold`, `flag`, `looked`, `cite` directly on this unit's pages — fix wrong footnote keys with `key REF/ROW/COL --set '^1^' --seen \"...\"`, link/answer marks with `refs`, and fix/review cell boxes with `pin` directly instead of sending them back to refresh; if you change a `key` or `fix` a figure, append `first-look REF` on that table at the end of the batch; only full table re-reads or structural/column changes go back as `unit` findings).",
        "- Emit `StructuredOutput` with `findings`. Skip prose narration between tool calls (keep any scratch list terse).",
    ]
    pkt_txt = "\n".join(pkt) + "\n"
    pkt_path = prep_dir / "review_packet.md"
    pkt_path.write_text(pkt_txt, encoding="utf-8")
    sec = round(time.time() - t0, 1)
    summary = {"enabled": True, "sec": sec, "cells": len(cell_refs), "reconciled": len(rec_cells),
               "sheets": len(sheets), "packet": str(pkt_path)}
    (prep_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**summary, "text": pkt_txt}


# ------------------------------------------------------------------ refresh prep

def prep_refresh(run: dict, slug: str, uid: str, note_text: str | None = None, cfg: dict | None = None) -> dict:
    """Claim refresh, apply zero-edit auto-name/part, check zero-agent fast path, and render targeted crops."""
    t0 = time.time()
    if not enabled(cfg):
        return {"enabled": False}
    h = H.load(slug)
    u = next((x for x in h.get("unit", []) if x["id"] == uid), None)
    if not u or not u.get("pages"):
        return {"enabled": True, "sec": 0.0, "auto_done": False}
    pages = sorted(set(u["pages"]))
    prep_dir = Path(run["dir"]) / "prep"
    prep_dir.mkdir(parents=True, exist_ok=True)
    by = run["by"]

    # Step 1: Claim refresh through dig-a first so stale-claim and other-holder checks run before any mutation
    rc_claim, _ = UP._run_diga(run, ["harness", "refresh", slug, uid], by=by, timeout=90)
    if rc_claim != 0:
        return {"enabled": False, "sec": round(time.time() - t0, 1), "auto_done": False}
    times = R.unit_times(slug)
    claim = (times.get(uid) or {}).get("claimed")
    if not claim or claim.get("by") != lib.who(by):
        return {"enabled": False, "sec": round(time.time() - t0, 1), "auto_done": False}

    # Step 2: Safe zero-edit auto-name and auto-part on unit's pages after owning the claim
    mp = lib.read_map(slug)
    auto_named, auto_parted = [], []
    for pg in pages:
        els = [e for e in element.all_elements(slug, pages={pg}) if not e.state().get("retired")]
        auto_named.extend(UP.auto_name_page(slug, pg, els, mp, by))
        auto_parted.extend(UP.auto_part_page(slug, pg, els, mp, by))
    c = R.checklist(slug, u, times)

    # Step 3: Zero-agent mechanical fast path when no review note and 0 items & 0 verify problems remain!
    if not (note_text or "").strip() and not c["items"]:
        probs = H.verify(slug, u, h, fresh=True)
        if not probs:
            rep = Path(run["dir"]) / "report.md"
            rep.write_text(
                f"Mechanical refresh of {uid} completed with zero agent tokens: "
                f"auto-named {len(auto_named)}, auto-parted {len(auto_parted)}, 0 checklist items left, hand-in verified.\n"
                "harness: nothing\n", encoding="utf-8")
            rc, out = UP._run_diga(run, ["harness", "done", slug, uid, "--refresh", "--report", str(rep)], by=by, timeout=120)
            if rc == 0:
                sec = round(time.time() - t0, 1)
                summary = {"enabled": True, "sec": sec, "auto_done": True, "items": 0,
                           "auto_named": len(auto_named), "auto_parted": len(auto_parted)}
                (prep_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
                return summary

    # Step 4: Identify touched pages & cells from checklist items + review task note
    touched_pages: set[int] = set()
    eye_cells: list[str] = []
    seen_c: set[str] = set()

    def _add_c(ref_s: str):
        if ref_s not in seen_c and len(eye_cells) < 48:
            seen_c.add(ref_s)
            eye_cells.append(ref_s)

    for text_blob in [note_text or ""] + [f"{it.get('where', '')} {it.get('what', '')}" for it in c["items"]]:
        for m in CELL_REF_RX.finditer(text_blob):
            pg = int(m.group(1))
            if pg in pages:
                touched_pages.add(pg)
                _add_c(f"{slug}/p{pg}/{m.group(2)}/{m.group(3)}/{m.group(4)}")
        for m in PAGE_REF_RX.finditer(text_blob):
            pg = int(m.group(1))
            if pg in pages:
                touched_pages.add(pg)
    for it in c["items"]:
        for cell in it.get("cells") or []:
            wh = it.get("where") or ""
            if wh.startswith(f"{slug}/p") and "/" in cell:
                _add_c(f"{wh}/{cell}")
    if not touched_pages:
        touched_pages = set(pages)

    # Render compact contact sheets for touched pages/cells in one batched `dig-a do -q` call
    jobs: list[tuple[str, list[str], Path, list[str] | None]] = []
    for idx in range(0, len(eye_cells), REV_SHEET_CELLS):
        chunk = eye_cells[idx:idx + REV_SHEET_CELLS]
        n = idx // REV_SHEET_CELLS + 1
        p = prep_dir / f"ref_crops_{n}.png"
        jobs.append(("crops", ["view", *chunk, "--dpi", "450", "--out", str(p)], p, chunk))
    for pg in sorted(touched_pages)[:4]:
        p = prep_dir / f"ref_p{pg}_cells.png"
        jobs.append((f"page_p{pg}", ["view", f"{slug}/p{pg}", "--cells", "--dpi", "95", "--out", str(p)], p, None))
    rendered = _render_batched(run, jobs)

    # Gather OCR hints / open issues / reconcile summaries only on touched pages
    touched_els = [e for e in element.all_elements(slug, pages=touched_pages) if not e.state().get("retired")]
    touched_tables = [e for e in touched_els if e.state().get("kind") == "table" and e.state().get("base")
                      and e.ref.element not in ("head", "footnotes", "contents")]
    pkt = [
        f"## Pre-prepared refresh packet for {slug} {uid} (refresh ALREADY claimed; skip `dig-a harness refresh`)",
        f"- Touched pages: {sorted(touched_pages)} (unit pages {pages}); remaining checklist items: {len(c['items'])}",
    ]
    if auto_named or auto_parted:
        pkt.append(f"- Mechanical prep auto-named {len(auto_named)}, auto-parted {len(auto_parted)}.")
    sheets = rendered.get("sheets") or []
    if sheets:
        pkt += ["", "### Pre-rendered images (Read directly on Turn 1 without running `dig-a view`)"]
        for sh in sheets:
            if sh["cells"]:
                pkt.append(f"- [{sh['kind']}] `{sh['path']}` ({len(sh['cells'])} cells): " + ", ".join(x.split("/", 1)[-1] for x in sh["cells"]))
            else:
                pkt.append(f"- [{sh['kind']}] `{sh['path']}`")
    if c["items"]:
        pkt += ["", f"### Refresh checklist ({len(c['items'])} items)"]
        for idx, it in enumerate(c["items"][:40], 1):
            pkt.append(f"{idx}. [{it['kind']}] `{it['where']}`: {str(it['what'])[:220]}")
            if it.get("fix"):
                pkt.append(f"   fix: {str(it['fix'])[:180]}")
        if len(c["items"]) > 40:
            pkt.append(f"… ({len(c['items']) - 40} more; run `dig-a harness refresh-list {slug} {uid} --all`)")
    else:
        pkt += ["", "### Refresh checklist: 0 items (only the coordinator/review note above needs work)."]

    iss_lines = UP._open_issues_summary(touched_els)
    if iss_lines:
        pkt += ["", "### Open issues on touched pages"] + iss_lines[:40]
    rec_lines: list[str] = []
    for el in touched_tables:
        rec_lines.extend(UP._reconcile_summary(el))
    if rec_lines:
        pkt += ["", "### Reconcile summary"] + rec_lines[:35]
    ocr_hints: list[str] = []
    for pg in sorted(touched_pages):
        pg_els = [e for e in touched_els if e.ref.page == pg]
        ocr_hints.extend(UP._unboxed_ocr_hints(slug, pg, pg_els, prep_dir))
    if ocr_hints:
        pkt += ["", "### Unboxed OCR coordinates"] + ocr_hints[:35]

    pkt += [
        "",
        "### Fast refresh workflow",
        "- The refresh is already claimed: do NOT re-run `dig-a harness refresh`.",
        "- Read pre-rendered images in parallel, then batch ALL mutations via `.venv/bin/dig-a do -q <<'EOF' ... EOF ; "
        f".venv/bin/dig-a harness done {slug} {uid} --refresh --dry-run`.",
        "- Skip prose narration between tool calls; write `report.md` and run `harness done --refresh` as soon as dry-run accepts.",
    ]
    pkt_txt = "\n".join(pkt) + "\n"
    pkt_path = prep_dir / "refresh_packet.md"
    pkt_path.write_text(pkt_txt, encoding="utf-8")
    sec = round(time.time() - t0, 1)
    summary = {"enabled": True, "sec": sec, "auto_done": False, "items": len(c["items"]),
               "sheets": len(sheets), "packet": str(pkt_path)}
    (prep_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**summary, "text": pkt_txt}


# ------------------------------------------------------------------ step prep

def prep_step(run: dict, slug: str, cfg: dict | None = None) -> dict:
    """Pre-compute status, unfiled harness lines, open complaints, and benchmark cache state for a book step."""
    t0 = time.time()
    if not enabled(cfg):
        return {"enabled": False}
    prep_dir = Path(run["dir"]) / "prep"
    prep_dir.mkdir(parents=True, exist_ok=True)
    sdir = lib.source_dir(slug)
    pkt = [
        f"## Pre-prepared step packet for `{slug}` (zero-token prep; skip initial status/unfiled shell reads)",
        f"- Book folder: `{sdir}` (`brief.txt`, `harness.toml`, `notes.md`, `hints/`, `method/experiments.toml`)",
    ]

    # Unfiled harness: lines
    try:
        unfiled = H.unfiled_reports(slug) if hasattr(H, "unfiled_reports") else None
    except Exception:          # noqa: BLE001
        unfiled = None
    if unfiled is None:
        rc, out = UP._run_diga(run, ["complaints", slug, "--unfiled"], timeout=30)
        if rc == 0 and out.strip():
            pkt += ["", "### Unfiled `harness:` lines (`dig-a complaints --unfiled`)"] + out.strip().splitlines()[:50]
    elif unfiled:
        pkt += ["", f"### Unfiled `harness:` lines ({len(unfiled)})"]
        for u_item in unfiled[:40]:
            pkt.append(f"- {u_item}")

    # Open complaints
    try:
        cs = H.complaints(slug)
        opens = [c for c in cs.values() if c.get("status") == "open"]
        if opens:
            pkt += ["", f"### Open complaints ({len(opens)})"]
            for c in sorted(opens, key=lambda x: (-int(x.get("reports") or 1), x["id"]))[:25]:
                pkt.append(f"- {c['id']} (x{c.get('reports', 1)}, {c.get('scope')}): {str(c.get('text') or '')[:160]}")
    except Exception:          # noqa: BLE001
        pass

    # Benchmark & cached baseline info
    try:
        h = H.load(slug)
        bench = (h.get("benchmark") or {}).get("elements") or []
        if bench:
            pkt += [
                "",
                f"### Benchmark ({len(bench)} tables): `dig-a reading-trial` now runs tables & repeats in parallel and reuses unchanged baselines (~45-75s).",
                "Run `dig-a reading-trial` synchronously (no `nohup`/`sleep` polling needed).",
            ]
    except Exception:          # noqa: BLE001
        pass

    pkt += [
        "",
        "### Fast step workflow",
        "- Batch ALL complaint filings (`complaints --file/--same/--nothing/--fixed`) in ONE `.venv/bin/dig-a do -q <<'EOF' ... EOF` call.",
        "- Brief/hint edits no longer invalidate accepted units' `recheck()` signatures, so `harness improve` finishes in seconds after `judge`.",
        "- Emit no narration between tool calls.",
    ]
    pkt_txt = "\n".join(pkt) + "\n"
    pkt_path = prep_dir / "step_packet.md"
    pkt_path.write_text(pkt_txt, encoding="utf-8")
    sec = round(time.time() - t0, 1)
    summary = {"enabled": True, "sec": sec, "packet": str(pkt_path)}
    (prep_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**summary, "text": pkt_txt}


# ------------------------------------------------------------------ plan prep

def prep_plan(run: dict, slug: str, cfg: dict | None = None) -> dict:
    """Deterministic zero-token pre-survey before a plan run starts on Opus."""
    t0 = time.time()
    if not enabled(cfg):
        return {"enabled": False}
    prep_dir = Path(run["dir"]) / "prep"
    prep_dir.mkdir(parents=True, exist_ok=True)
    pkt = [f"## Pre-prepared plan survey for `{slug}` (zero-token prep)"]

    # 1. PDF page count + outline/TOC bookmarks
    n_pages = 0
    try:
        import pymupdf
        with pymupdf.open(lib.blob(slug)) as doc:
            n_pages = len(doc)
            toc = doc.get_toc() or []
        pkt.append(f"- PDF pages: {n_pages}")
        if toc:
            pkt.append(f"- PDF outline bookmarks ({len(toc)} entries, first 30):")
            for lvl, title, pg in toc[:30]:
                pkt.append(f"  {'  ' * max(0, lvl - 1)}p{pg}: {title[:90]}")
    except Exception:          # noqa: BLE001
        pass

    # Sibling books sharing the same series prefix
    try:
        prefix = "-".join(slug.split("-")[:2])
        siblings = []
        if len(prefix) >= 3:
            for d in sorted((lib.home() / "sources").iterdir()):
                if d.is_dir() and d.name != slug and d.name.startswith(prefix) and (d / "harness.toml").is_file():
                    siblings.append(d.name)
        if siblings:
            latest = siblings[-1]
            sdir = lib.source_dir(latest)
            hints = sorted(p.name for p in (sdir / "hints").glob("*")) if (sdir / "hints").is_dir() else []
            checks_py = sorted(p.name for p in sdir.glob("check_*.py"))
            extra = []
            if hints:
                extra.append(f"hints: {', '.join(hints[:8])}")
            if checks_py:
                extra.append(f"checks: {', '.join(checks_py[:4])}")
            if (sdir / "numbers.json").is_file():
                extra.append("numbers.json")
            pkt += [
                "",
                f"### Sibling edition(s) already extracted: {', '.join(siblings)}",
                f"- Reuse layout/brief/hint/check conventions from `{latest}` where print matches (inspect `{sdir / 'harness.toml'}`, `{sdir / 'brief.txt'}`"
                + (f", {'; '.join(extra)}" if extra else "") + ").",
            ]
    except Exception:          # noqa: BLE001
        pass

    # 3. Render front contact sheet (p1..min(16, n_pages)) + evenly spaced sample sheet in-process
    sheets: list[dict] = []
    if n_pages > 0:
        from . import pdf
        blob = lib.blob(slug)
        front_pages = list(range(1, min(16, n_pages) + 1))
        p_front = prep_dir / "sheet_front.png"
        try:
            pdf.sheet(blob, front_pages, p_front, cols=4, dpi=45)
            if p_front.is_file():
                sheets.append({"kind": f"front_sheet (p1..{front_pages[-1]})", "path": str(p_front)})
        except Exception:          # noqa: BLE001
            pass
        if n_pages > 20:
            step = max(1, n_pages // 16)
            samp_pages = list(range(1, n_pages + 1, step))[:16]
            p_samp = prep_dir / "sheet_sample.png"
            try:
                pdf.sheet(blob, samp_pages, p_samp, cols=4, dpi=45)
                if p_samp.is_file():
                    sheets.append({"kind": f"sample_sheet (every {step}p)", "path": str(p_samp)})
            except Exception:          # noqa: BLE001
                pass
    if sheets:
        pkt += ["", "### Pre-rendered contact sheets (Read in parallel on Turn 1)"]
        for sh in sheets:
            pkt.append(f"- [{sh['kind']}] `{sh['path']}`")

    # 4. Fast OCR on front 6 pages (title / contents) if not yet cached
    if n_pages > 0:
        front_pages = list(range(1, min(6, n_pages) + 1))
        try:
            todo = [p for p in front_pages if words.load_words(slug, p) is None]
            if todo:
                if not readers.is_custom(readers.default_reader("table")) and not words.engine_missing("paddle", slug):
                    words.run_paddle_words(slug, todo, words.DPI)
                elif not words.engine_missing("rapid", slug):
                    words.run_rapid_words(slug, todo, words.DPI, min(3, len(todo)))
            pkt.append(f"- Word OCR ready on front pages {front_pages}.")
        except Exception:          # noqa: BLE001
            pass

    pkt += [
        "",
        "### Fast plan workflow",
        "- Read the contact sheets above (and sibling `harness.toml`/`brief.txt` if listed) on Turn 1.",
        "- Batch repetitive CLI calls (`map-add`, `map-set`, `pin`, `name`, `part`, `confirm`, `decide`, `structure --apply`) via `.venv/bin/dig-a do -q <<'EOF' ... EOF`.",
        "- Keep image reads compact (use contact sheets rather than 25+ individual `dig-a view` calls). Emit no narration between tool calls.",
    ]
    pkt_txt = "\n".join(pkt) + "\n"
    pkt_path = prep_dir / "plan_packet.md"
    pkt_path.write_text(pkt_txt, encoding="utf-8")
    sec = round(time.time() - t0, 1)
    summary = {"enabled": True, "sec": sec, "pages": n_pages, "sheets": len(sheets), "packet": str(pkt_path)}
    (prep_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**summary, "text": pkt_txt}
