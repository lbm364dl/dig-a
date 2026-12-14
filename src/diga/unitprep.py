"""Mechanical preparation before a unit run's agent starts.

Runs deterministic, parallel work across a unit's pages with zero agent tokens:
word OCR, safe pre-reads, pinning, naming, map-item assignment, arithmetic checks,
zero-edit bulk settlement, first-look crop verification, pre-rendered box overlays
and cell contact sheets, and per-page work packets listing only what still needs
an agent's judgement.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import re
import shlex
import threading
import time
from pathlib import Path

from . import coverage, element, firstlook, harness as H, items as I, lib, names, numfmt, pin, readers, reconcile, structure, words

PREP_BY_PREFIX = "dig-a unit prep (before unit "
MAX_CROP_CELLS = 48
SHEET_CELLS = 16
KEY_SHEET_CELLS = 12
CELL_REF_RX = re.compile(r"\bp(\d+)/([A-Za-z0-9_-]+)/(r\d+)/([A-Za-z0-9_-]+)\b")
PAGE_CELL_REF_RX = re.compile(r"\bp(\d+)\s+(r\d+)/([A-Za-z0-9_-]+)\b")
HEAD_META_VALUES = frozenset({"page", "running_head", "running", "title", "title_fr", "title_en", "subtitle", "subtitle_fr",
                              "unit", "units", "note", "notes", "head", "header", "footer", "table", "section"})


def prep_by(run: dict) -> str:
    return f"{PREP_BY_PREFIX}{run['id']})"


def config(cfg: dict | None = None) -> dict:
    from . import runner
    c = (cfg if cfg is not None else runner.config()).get("unit_prep") or {}
    env_en = os.environ.get("DIGA_UNIT_PREP", "").strip().lower()
    env_par = os.environ.get("DIGA_PARALLEL_PAGES", "").strip().lower()
    env_pb = os.environ.get("DIGA_PRE_BLOCKS", "").strip().lower()
    en = c.get("enabled", True) if not env_en else env_en not in ("0", "false", "off", "no")
    par = c.get("parallel_pages", True) if not env_par else env_par not in ("0", "false", "off", "no")
    pre_blk = c.get("pre_blocks", True) if not env_pb else env_pb not in ("0", "false", "off", "no")
    return {
        "enabled": bool(en),
        "parallel_pages": bool(par),
        "max_workers": int(c.get("max_workers", 4) or 4),
        "pre_read": bool(c.get("pre_read", True)),
        "pre_blocks": bool(pre_blk),
        "pre_first_look": bool(c.get("pre_first_look", True)),
        "pre_sheets": bool(c.get("pre_sheets", True)),
    }


def book_ocr_dpi(slug: str) -> int:
    src = lib.source(slug)
    if src.get("ocr_dpi"):
        return int(src["ocr_dpi"])
    wdir = lib.cache_dir(slug) / "words"
    if wdir.is_dir():
        dpis: list[int] = []
        for p in sorted(wdir.glob("p*.json"))[-12:]:
            d = lib.read_json(p)
            if isinstance(d, dict) and d.get("dpi"):
                dpis.append(int(d["dpi"]))
        if dpis:
            return max(set(dpis), key=dpis.count)
    return words.DPI


def _book_aux_habits(slug: str, target_pages: set[int]) -> dict:
    """Detect whether recent pages before the unit routinely carry build, text (blocks), head, or footnotes elements."""
    pdir = lib.source_dir(slug) / "pages"
    if not pdir.is_dir():
        return {"build": False, "text_blocks": False, "head": False, "footnotes": False}
    min_pg = min(target_pages) if target_pages else 999999
    all_dirs = sorted(
        ((int(d.name), d) for d in pdir.iterdir() if d.is_dir() and d.name.isdigit() and int(d.name) not in target_pages),
        key=lambda x: (0 if x[0] < min_pg else 1, abs(x[0] - min_pg)),
    )
    seen_pages = 0
    counts = {"build": 0, "text_blocks": 0, "head": 0, "footnotes": 0}
    for _pg, d in all_dirs[:12]:
        seen_pages += 1
        for k in ("build", "head", "footnotes"):
            if (d / k / "events.jsonl").is_file():
                counts[k] += 1
        tev = d / "text" / "events.jsonl"
        if tev.is_file():
            try:
                head_txt = tev.read_text(encoding="utf-8", errors="replace")[:4000].lower()
                is_blk = '"blocks"' in head_txt or '"block"' in head_txt or '"page build"' in head_txt
                if not is_blk:
                    rdir = d / "text" / "readings"
                    if rdir.is_dir():
                        for rf in list(rdir.glob("*.json"))[:2]:
                            if '"blocks"' in rf.read_text(encoding="utf-8", errors="replace")[:2000]:
                                is_blk = True
                                break
                if is_blk:
                    counts["text_blocks"] += 1
            except OSError:
                pass
    if seen_pages < 2:
        return {"build": False, "text_blocks": False, "head": False, "footnotes": False}
    return {k: v >= max(2, seen_pages // 2) for k, v in counts.items()}


def _footnotes_box(slug: str, page: int) -> list[float] | None:
    """Estimate a bottom-of-page footnote band from OCR tokens, or None if none is visible."""
    toks = words.tokens(slug, page) or []
    if not toks:
        return None
    by_line: dict[int, list[dict]] = {}
    for t in toks:
        b = t.get("box")
        if not b or b[1] < 300:
            continue
        by_line.setdefault(round(b[1] / 12), []).append(t)
    note_y = None
    last_num_y = 0.0
    sorted_lines = sorted(by_line.items())
    for _k, line in sorted_lines:
        line.sort(key=lambda t: t["box"][0])
        txt_l = " ".join(str(t.get("text") or "") for t in line)
        num_toks = sum(1 for t in line if re.fullmatch(r"[\d.,]+", str(t.get("text") or "").strip()))
        if num_toks >= 2 and sum(ch.isdigit() for ch in txt_l) >= 3:
            last_num_y = max(last_num_y, max(t["box"][3] for t in line))
    for _k, line in sorted_lines:
        txt = " ".join(str(t.get("text") or "") for t in line)
        y0 = min(t["box"][1] for t in line)
        if y0 >= 400 and re.search(r"\b(?:note|notes|nota|remarque|observation)\s*:", txt, re.I):
            note_y = y0
            break
        digits = sum(ch.isdigit() for ch in txt)
        letters = sum(ch.isalpha() for ch in txt)
        if y0 >= 440 and (last_num_y == 0.0 or y0 >= last_num_y + 12) and re.match(r"^(?:[\*\†\‡\¹\²\³\⁴\⁵\⁶\⁷\⁸\⁹]|\d{1,2}\)?)\s+[A-Za-zÀ-ÿ]", txt):
            if letters >= 12 and letters > digits * 2:
                note_y = y0
                break
        if last_num_y >= 300 and y0 >= last_num_y + 18 and letters >= 25 and letters > digits * 4:
            note_y = y0
            break
    if note_y is None:
        return None
    return [0, max(380, int(note_y) - 18), 1000, 1000]


def _page_top_text(slug: str, page: int, y_max: float = 360.0) -> str:
    toks = words.tokens(slug, page) or []
    return " ".join(str(t.get("text") or "") for t in toks if (t.get("box") or [0, 999])[1] <= y_max).lower()


def _hint_matches_page(hint_path: Path, top_text: str) -> bool:
    if not hint_path.is_file() or not top_text:
        return False
    txt = hint_path.read_text(encoding="utf-8", errors="replace").lower()
    years = set(re.findall(r"\b(?:18|19|20)\d{2}\b", txt))
    if years:
        matched_y = sum(1 for y in years if y in top_text)
        if matched_y < max(1, len(years) // 2):
            return False
    # Check that distinctive column group prefixes in the hint appear on the page header
    m = re.search(r"return exactly these (\d+) columns", txt)
    if m:
        cols_block = txt[m.end():m.end() + 500]
        prefixes = {p for p in re.findall(r"\b([a-z]{4,})_\d", cols_block) if p not in ("year", "col")}
        if prefixes and not any(p[:4] in top_text for p in prefixes):
            return False
        if len(top_text.split()) < 6:
            return False
    return True


def select_table_hint(slug: str, page: int, unit: dict, h: dict) -> Path | None:
    src = lib.source_dir(slug)
    explicit = unit.get("hint") or (h.get("prep") or {}).get("hint") or (h.get("method") or {}).get("hint")
    if explicit:
        p = Path(explicit) if Path(explicit).is_absolute() else src / explicit
        return p if p.is_file() else None
    root_hints = sorted(src.glob("hint*.txt"))
    if len(root_hints) == 1:
        return root_hints[0]
    el_name = unit.get("element")
    top = _page_top_text(slug, page)
    for spec in (h.get("benchmark") or {}).get("elements") or []:
        if "|" not in spec:
            continue
        ref_part, hint_rel = spec.split("|", 1)
        part_name = ref_part.split("/", 1)[-1]
        if el_name and part_name != el_name:
            continue
        cand = src / hint_rel.strip()
        if _hint_matches_page(cand, top):
            return cand
    return None


def _run_diga(run: dict, argv: list[str], by: str | None = None, timeout: int = 600,
              extra_env: dict[str, str] | None = None) -> tuple[int, str]:
    from . import runner
    cmd = list(argv)
    if by and "--by" not in cmd and cmd[0] not in ("view", "harness"):
        cmd += ["--by", by]
    res = runner.dig_a(run, cmd, timeout=timeout, extra_env=extra_env)
    return int(res.get("exit", 1)), str(res.get("out") or "")


def _pre_read_one(run: dict, slug: str, page: int, name: str, kind: str, hint_file: Path | None, times: int,
                  blocks: bool, no_tables: bool, box: list[float] | None, by: str,
                  extra_env: dict[str, str] | None = None, reader: str | None = None) -> dict:
    el = element.Element(lib.Ref(slug, page, name))
    if el.exists():
        return {"ref": str(el.ref), "skipped": True}
    argv = ["read", f"{slug}/p{page}", "--as", name, "--kind", kind]
    if reader:
        argv += ["--reader", reader]
    if hint_file and hint_file.is_file():
        argv += ["--hint-file", str(hint_file)]
    if blocks:
        argv.append("--blocks")
    if no_tables:
        argv.append("--no-tables")
    if box:
        argv += ["--box", *(str(int(v)) for v in box)]
    if times > 1 and not blocks:
        argv += ["--times", str(times)]
    t0 = time.time()
    eff_reader = reader or (None if blocks else readers.default_reader(kind))
    is_custom_call = bool(eff_reader and readers.is_custom(eff_reader))
    if blocks:
        pre_timeout = 120
    elif name in ("head", "footnotes"):
        pre_timeout = 240 if is_custom_call else 120
    else:
        pre_timeout = 420 if is_custom_call else 210
    call_env = {"DIGA_NO_REMIND": "1", **(extra_env or {})}
    rc, out = _run_diga(run, argv, by=by, timeout=pre_timeout, extra_env=call_env)
    if rc == 0 and kind == "table" and not blocks and el.exists():
        st = el.state()
        rows = list((st.get("rows") or {}).values())
        rids = list((st.get("rows") or {}).keys())
        cids = [c["id"] for c in (st.get("columns") or [])]
        if len(rows) >= 2 and rids and cids:
            tot = sum(1 for cs in rows for v in cs.values() if str(v or "").strip())
            echo = sum(1 for cs in rows for cid, v in cs.items() if str(v or "").strip().lower() == cid.lower())
            if tot > 0 and echo / tot >= 0.6 and st.get("base"):
                old_base = str(st["base"])
                rr_argv = ["reread", str(el.ref), "--hint",
                           "Transcribe the actual printed text in each row; never repeat column names as cell values."]
                if reader:
                    rr_argv += ["--reader", reader]
                if hint_file and hint_file.is_file():
                    rr_argv += ["--hint-file", str(hint_file)]
                if box:
                    wbox = [box[0], max(0, int(box[1]) - 20), box[2], box[3]]
                    rr_argv += ["--box", *(str(int(v)) for v in wbox)]
                rc2, out2 = _run_diga(run, rr_argv, by=by, timeout=pre_timeout, extra_env=call_env)
                new_rids = [e["reading"] for e in el.events() if e.get("event") == "reading" and e.get("reading") != old_base]
                if rc2 == 0 and new_rids:
                    new_rid = new_rids[-1]
                    rd2 = el.reading(new_rid)
                    r2_rows = [r.get("cells") or {} for r in (rd2.get("rows") or [])]
                    tot2 = sum(1 for cs in r2_rows for v in cs.values() if str(v or "").strip())
                    echo2 = sum(1 for cs in r2_rows for cid, v in cs.items() if str(v or "").strip().lower() == cid.lower())
                    if tot2 > 0 and echo2 / tot2 < 0.5:
                        d_argv = ["diagnose", str(el.ref), "--kind", "misread",
                                  "--rows", f"{rids[0]}..{rids[-1]}", "--cols", ",".join(cids),
                                  "--from-reading", new_rid,
                                  "--reason", "degenerate reading echoed column names as cell values"]
                        d_rc, d_out = _run_diga(run, d_argv, by=by, timeout=30)
                        m_id = re.search(r"\b(i\d{3,})\b", d_out) if d_rc == 0 else None
                        if m_id:
                            rc, out = _run_diga(run, ["adopt", str(el.ref), new_rid,
                                                      "--reason", "replace degenerate column-echo reading",
                                                      "--answers", m_id.group(1)], by=by, timeout=30)
    return {"ref": f"{slug}/p{page}/{name}", "rc": rc, "sec": round(time.time() - t0, 1), "out": out[-300:]}


def _is_blocks_element(el, st: dict) -> bool:
    if st.get("blocks"):
        return True
    base = st.get("base")
    if not base:
        return False
    try:
        from . import blocks as _B

        return _B.is_blocks_reading(el.reading(base))
    except Exception:          # noqa: BLE001
        return False


def auto_name_page(slug: str, page: int, els: list, mp: list, by: str) -> list[str]:
    named: list[str] = []
    live = [e for e in els if not e.state().get("retired") and e.state().get("base")]
    if not live:
        return named
    proposed = names.page_names(slug, page, live, mp, {})
    for el in live:
        st = el.state()
        if st.get("name"):
            continue
        if el.ref.element == "build" or (el.ref.element == "text" and _is_blocks_element(el, st)):
            el.set_name("Page build", "ours", by, source="unit-prep")
            named.append(f"{el.ref} -> Page build")
            continue
        hit = proposed.get(el.ref.element)
        if hit:
            nm, src_kind, _rule = hit
            try:
                nm = names.check(nm, src_kind)
                el.set_name(nm, src_kind, by, source="unit-prep")
                named.append(f"{el.ref} -> {nm}")
            except lib.DigaError:
                pass
    return named


def auto_part_page(slug: str, page: int, els: list, mp: list, by: str) -> list[str]:
    assigned: list[str] = []
    furniture = [m for m in mp if m.get("kind") in ("furniture", "page") and page in (m.get("pdf_pages") or [])]
    tables = [m for m in mp if m.get("kind") in ("table", "entry") and page in (m.get("pdf_pages") or [])]
    for el in els:
        st = el.state()
        if st.get("retired") or not st.get("base") or I.part_of(el) is not None:
            continue
        en = el.ref.element
        is_build = en == "build" or (en == "text" and _is_blocks_element(el, st))
        try:
            if (en == "head" or is_build) and len(furniture) == 1:
                role = "head" if en == "head" else "build"
                I.set_part(el, furniture[0]["id"], role, by)
                assigned.append(f"{el.ref} -> {furniture[0]['id']} ({role})")
            elif len(tables) == 1:
                role = "footnotes" if en.startswith("footnotes") else "table" if st["kind"] == "table" else "text"
                I.set_part(el, tables[0]["id"], role, by)
                assigned.append(f"{el.ref} -> {tables[0]['id']} ({role})")
        except lib.DigaError:
            pass
    return assigned


def _row_label(st: dict, row_id: str, col_id: str) -> str:
    """Return a short printed row label for inline summaries, falling back to col1 on multi-label tables."""
    cols = st.get("columns") or []
    if not row_id or not cols:
        return ""
    row_cells = (st.get("rows") or {}).get(row_id) or {}
    col0 = cols[0]["id"]
    if col_id == col0:
        return ""
    lbl = str(row_cells.get(col0) or "").strip().replace("\n", " ")[:40]
    if not lbl and len(cols) >= 2:
        col1 = cols[1]["id"]
        if col1 != col_id:
            cand = str(row_cells.get(col1) or "").strip().replace("\n", " ")[:40]
            if any(ch.isalpha() for ch in cand):
                lbl = cand
    return lbl


def _suite_disagreements(els: list) -> list[dict]:
    """Collect top DigaSuite disputed / low-confidence cells across live tables on a page."""
    items: list[tuple[tuple, dict]] = []
    for el in els:
        if el.ref.element in ("head", "footnotes", "contents"):
            continue
        st = el.state()
        if st.get("retired") or not st.get("base") or st["kind"] != "table":
            continue
        ev = pin.reading_evidence(el, st)
        if not ev["disagreements"] and not ev["confidence"]:
            continue
        fmt = numfmt.of(el.ref.slug, el.ref)
        col0 = st["columns"][0]["id"] if st.get("columns") else None
        seen_rc: set[tuple[str, str]] = set()
        for d in ev["disagreements"]:
            if d.get("how") != "disputed_kept_vlm" or float(d.get("cell_conf") or 0.0) < 0.70:
                continue
            r, c = d.get("row_id"), d.get("col_id")
            if not r or not c or r not in st["rows"] or c not in (st["rows"].get(r) or {}):
                continue
            seen_rc.add((r, c))
            row_cells = st["rows"].get(r) or {}
            val = str(row_cells.get(c) or "").strip()
            lbl = _row_label(st, r, c)
            is_fig = (c != col0) and bool(pin.isfig(val, fmt) or pin.isfig(d.get("cell") or "", fmt))
            rec = {
                "ref": f"{el.ref}/{r}/{c}",
                "row": r,
                "col": c,
                "label": lbl,
                "stored": val,
                "vlm": str(d.get("vlm") or ""),
                "cell": str(d.get("cell") or ""),
                "how": "disputed_kept_vlm",
                "cell_conf": float(d.get("cell_conf") or 0.0),
                "conf": ev["confidence"].get((r, c)),
                "is_fig": is_fig,
            }
            items.append(((2, 1 if is_fig else 0, rec["cell_conf"]), rec))
        for (r, c), conf in ev["confidence"].items():
            if (r, c) in seen_rc or conf >= 0.75:
                continue
            if r not in st["rows"] or c not in (st["rows"].get(r) or {}):
                continue
            row_cells = st["rows"].get(r) or {}
            val = str(row_cells.get(c) or "").strip()
            if not val:
                continue
            lbl = _row_label(st, r, c)
            is_fig = (c != col0) and bool(pin.isfig(val, fmt))
            rec = {
                "ref": f"{el.ref}/{r}/{c}",
                "row": r,
                "col": c,
                "label": lbl,
                "stored": val,
                "vlm": ev["base_cells"].get((r, c), val),
                "cell": "",
                "how": ev["verified_by"].get((r, c), "low_conf"),
                "cell_conf": 0.0,
                "conf": float(conf),
                "is_fig": is_fig,
            }
            items.append(((1, 1 if is_fig else 0, 1.0 - float(conf)), rec))
    items.sort(key=lambda x: x[0], reverse=True)
    return [rec for _prio, rec in items]


def _collect_eye_cells(slug: str, page: int, els: list, verify_problems: list[str],
                       rec_plans: dict[str, dict] | None = None,
                       suite_items: list[dict] | None = None) -> list[str]:
    cells: list[str] = []
    seen: set[str] = set()

    def add(ref_str: str):
        if ref_str not in seen and len(cells) < MAX_CROP_CELLS:
            seen.add(ref_str)
            cells.append(ref_str)

    for el in els:
        st = el.state()
        if st.get("retired") or not st.get("base") or st["kind"] != "table":
            continue
        for i in el.open_issues():
            if not i.get("decision") and i.get("row") and i.get("col"):
                add(f"{el.ref}/{i['row']}/{i['col']}")
        plan = (rec_plans or {}).get(str(el.ref))
        if plan:
            for p in plan.get("proposals") or []:
                if p.get("grade") == "contested" and p.get("row") and p.get("col"):
                    add(f"{el.ref}/{p['row']}/{p['col']}")
            for r, c in (plan.get("open") or {}).keys():
                add(f"{el.ref}/{r}/{c}")
        try:
            for pl in firstlook.places(el, st):
                if pl.get("row") and pl.get("col"):
                    add(f"{el.ref}/{pl['row']}/{pl['col']}")
        except Exception:          # noqa: BLE001
            pass
    suite_added = 0
    for it in (suite_items if suite_items is not None else _suite_disagreements(els)):
        if suite_added >= 6:
            break
        if it["is_fig"] and it["ref"] not in seen and len(cells) < MAX_CROP_CELLS:
            add(it["ref"])
            suite_added += 1
    main_tables = [
        el for el in els
        if el.ref.element not in ("head", "footnotes", "contents")
        and not el.state().get("retired")
        and el.state().get("base")
        and el.state().get("kind") == "table"
    ]
    sole_table = main_tables[0] if len(main_tables) == 1 else None
    sole_st = sole_table.state() if sole_table is not None else {}
    sole_rows = sole_st.get("rows") or {}
    sole_cols = {c["id"] for c in (sole_st.get("columns") or []) if c.get("id")}

    for prob in verify_problems:
        for m in CELL_REF_RX.finditer(prob):
            if int(m.group(1)) == page:
                add(f"{slug}/p{page}/{m.group(2)}/{m.group(3)}/{m.group(4)}")
        if sole_table is not None:
            for m in PAGE_CELL_REF_RX.finditer(prob):
                if int(m.group(1)) == page:
                    r_id, c_id = m.group(2), m.group(3)
                    if not sole_rows or (r_id in sole_rows and (not sole_cols or c_id in sole_cols)):
                        add(f"{sole_table.ref}/{r_id}/{c_id}")
    return cells


def _collect_keyed_cells(els: list, max_cells: int = 80) -> tuple[list[tuple[str, str, str]], int]:
    """Collect up to max_cells (cell_ref, stored_key, stored_val) plus total keyed cell count on main tables."""
    all_items: list[tuple[str, str, str]] = []
    for el in els:
        if el.ref.element in ("head", "footnotes", "contents"):
            continue
        st = el.state()
        if st.get("retired") or not st.get("base") or st["kind"] != "table":
            continue
        ks = el.keys(st)
        if not ks:
            continue
        col_order = {c["id"]: i for i, c in enumerate(st.get("columns") or [])}
        row_order = {r: i for i, r in enumerate(st.get("rows") or {})}
        for (r, c), k in sorted(ks.items(), key=lambda kv: (row_order.get(kv[0][0], 9999), col_order.get(kv[0][1], 9999))):
            v = str((st["rows"].get(r) or {}).get(c) or "")
            all_items.append((f"{el.ref}/{r}/{c}", str(k), v))
    return all_items[:max_cells], len(all_items)


def _table_first_row_y(tables: list, agg: str = "min") -> float | None:
    """Return top y0 permille of the first body row across tables, or None when unboxed."""
    ys: list[float] = []
    for el in tables:
        st = el.state()
        row_ids = list((st.get("rows") or {}).keys())
        if not row_ids:
            continue
        side = pin.load(el, st)
        found_y: float | None = None
        if side and not side.get("stale"):
            by_row: dict[str, list[float]] = {}
            for c in side.get("cells") or []:
                b = c.get("box")
                if not b or c.get("status") == "blank" or c.get("how") not in pin.BOXED:
                    continue
                by_row.setdefault(c["row"], []).append(float(b[1]))
            for rid in row_ids:
                if by_row.get(rid):
                    found_y = min(by_row[rid])
                    break
        if found_y is None:
            rboxes = pin.reading_cell_boxes(el, st)
            if rboxes:
                by_row_r: dict[str, list[float]] = {}
                for (rid, _cid), b in rboxes.items():
                    if b and len(b) == 4:
                        by_row_r.setdefault(rid, []).append(float(b[1]))
                for rid in row_ids:
                    if by_row_r.get(rid):
                        found_y = min(by_row_r[rid])
                        break
        if found_y is not None:
            ys.append(found_y)
    if not ys:
        return None
    return max(ys) if agg == "max" else min(ys)


_CELLS_OVERLAY_TRIGGERS = (
    "verify error:",
    "nobody looked at its boxes",
    "suspect boxes",
    "boxes the box rules flag",
    "grid's estimate, not a box",
    "cells with neither a box nor a reason",
    "boxes off the page",
)


def _needs_cells_overlay(problems: list[str]) -> bool:
    """Whether any remaining check requires whole-page pin --reviewed or has suspect/flagged boxes."""
    return any(any(tok in pr for tok in _CELLS_OVERLAY_TRIGGERS) for pr in problems)


def _render_page_images(slug: str, page: int, eye_cells: list[str], prep_dir: Path, run: dict,
                        key_cells: list[str] | None = None, footnotes_ref: str | None = None,
                        include_cells: bool = True, head_box: list[int] | None = None) -> dict:
    out: dict = {}
    jobs: list[tuple[str, list[str], Path, list[str] | None, str]] = []
    if include_cells:
        jobs.append(
            ("cells_png", ["view", f"{slug}/p{page}", "--cells", "--dpi", "95", "--out", str(prep_dir / f"p{page}_cells.png")],
             prep_dir / f"p{page}_cells.png", None, "cells")
        )
    elif head_box and len(head_box) == 4:
        head_path = prep_dir / f"p{page}_head.png"
        jobs.append(
            ("head_png", ["view", f"{slug}/p{page}", "--box", *(str(int(v)) for v in head_box), "--dpi", "180", "--out", str(head_path)],
             head_path, None, "head")
        )
    if footnotes_ref:
        fn_path = prep_dir / f"p{page}_footnotes.png"
        jobs.append(("footnotes_png", ["view", footnotes_ref, "--dpi", "300", "--pad", "25", "--out", str(fn_path)],
                     fn_path, None, "footnotes"))
    for idx in range(0, len(eye_cells), SHEET_CELLS):
        chunk = eye_cells[idx:idx + SHEET_CELLS]
        n = idx // SHEET_CELLS + 1
        key = "crops_png" if n == 1 else f"crops{n}_png"
        path = prep_dir / (f"p{page}_crops.png" if n == 1 else f"p{page}_crops{n}.png")
        jobs.append((key, ["view", *chunk, "--out", str(path)], path, chunk, "crops"))
    for idx in range(0, len(key_cells or []), KEY_SHEET_CELLS):
        chunk = (key_cells or [])[idx:idx + KEY_SHEET_CELLS]
        n = idx // KEY_SHEET_CELLS + 1
        key = "keys_png" if n == 1 else f"keys{n}_png"
        path = prep_dir / (f"p{page}_keys.png" if n == 1 else f"p{page}_keys{n}.png")
        jobs.append((key, ["view", *chunk, "--dpi", "450", "--out", str(path)], path, chunk, "keys"))
    if not jobs:
        return out
    cmds = [" ".join(shlex.quote(x) for x in argv) for _k, argv, _path, _chunk, _kind in jobs]
    if len(jobs) == 1:
        _run_diga(run, jobs[0][1])
    else:
        _run_diga(run, ["do", "-q", *(x for c in cmds for x in ("-c", c))])
    for k, _argv, path, chunk, kind in jobs:
        if path.is_file():
            out[k] = str(path)
            if chunk is not None and kind == "crops":
                out.setdefault("crop_sheets", []).append({"path": str(path), "cells": list(chunk)})
                if k == "crops_png":
                    out["crop_cells"] = list(chunk)
            elif chunk is not None and kind == "keys":
                out.setdefault("key_sheets", []).append({"path": str(path), "cells": list(chunk)})
    return out


def _readings_summary(el) -> list[str]:
    """Compare stored readings when a table has >=2 readings and their row counts differ."""
    rdir = el.dir / "readings"
    if not rdir.is_dir():
        return []
    rids = sorted(p.stem for p in rdir.glob("*.json"))
    if len(rids) < 2:
        return []
    st = el.state()
    base_id = st.get("base")
    stats = []
    for rid in rids:
        rd = el.reading(rid)
        rows = rd.get("rows") or []
        nfigs = sum(1 for row in rows for v in (row.get("cells") or {}).values() if re.search(r"\d", str(v or "")))
        stats.append((rid, len(rows), nfigs, rd.get("method", {}).get("reader") or ""))
    if len({x[1] for x in stats}) <= 1:
        return []
    lines = [f"readings `{el.ref}` ({len(stats)} stored; base={base_id}; run `dig-a readings {el.ref}` to compare):"]
    for rid, nrows, nfigs, rdr in stats:
        tag = " [BASE]" if rid == base_id else ""
        lines.append(f"  - {rid}{tag} ({rdr}): {nrows} rows, {nfigs} figure cells")
    return lines


def _reconcile_plan(el, errors: list[str] | None = None) -> dict | None:
    try:
        st = el.state()
        if st.get("kind") != "table" or not st.get("rows"):
            return None
        return reconcile.plan(el, st)
    except Exception as e:          # noqa: BLE001
        if errors is not None:
            errors.append(f"reconcile.plan({el.ref}): {type(e).__name__}: {e}")
        return None


def _reconcile_summary(el, plan: dict | None = None) -> list[str]:
    try:
        got = plan if plan is not None else _reconcile_plan(el)
        if not got:
            return []
        props = got.get("proposals") or []
        sums = got.get("sums") or []
        blocks = got.get("blocks") or []
        stands = got.get("stands") or []
        if not (props or sums or blocks or stands):
            return []
        plain = [p for p in props if p.get("grade") == "plain"]
        cont = [p for p in props if p.get("grade") == "contested"]
        M = got.get("measure")
        lines = [f"reconcile `{el.ref}`: {len(plain)} plain, {len(cont)} contested, {len(stands)} stands, "
                 f"{len(sums)} failing sums with reader candidates, {len(blocks)} blocks without candidate"
                 + (f" (`reconcile {el.ref} --accept plain` applies plain+stands)" if (plain or stands) else "")]
        for p in (plain + cont)[:30]:
            tag = str(p.get("grade") or "plain").upper() if p.get("grade") == "contested" else "plain"
            why_for = "; ".join(p.get("for") or [])[:70]
            why_ag = (" | AGAINST: " + "; ".join(p.get("against") or [])[:70]) if p.get("against") else ""
            meas = ""
            if tag == "CONTESTED" and M and p.get("shared"):
                bits = [reconcile.shared_words(M, f, p.get("kind")) for f in p["shared"][:2]]
                meas = " | measured: " + "; ".join(b[:120] for b in bits)
            lines.append(f"  [{tag}] {p['row']}/{p['col']}: {p.get('now')!r} -> {p.get('value')!r} ({why_for}{why_ag}{meas})")
        for s in sums[:12]:
            cands = []
            for (r, c), v in (s.get("single") or [])[:4]:
                cands.append(f"{r}/{c}={v!r}")
            for pair in (s.get("pairs") or [])[:2]:
                cands.append("+".join(f"{r}/{c}={v!r}" for (r, c), v in pair))
            if cands:
                lines.append(f"  [SUM] {s.get('sum', '')[:65]} (gap {s.get('gap')}): closes with {', '.join(cands)}")
        for b in blocks[:6]:
            lines.append(f"  [BLOCK] {b.get('sum', '')[:65]} (gap {b.get('gap')}): no single/pair reader candidate — inspect or crossread")
        return lines
    except Exception:          # noqa: BLE001
        return []


def _structure_summary(el, prep_dir: Path | None = None, run: dict | None = None) -> list[str]:
    try:
        st = el.state()
        if st.get("kind") != "table" or not st.get("rows") or len(st.get("columns") or []) <= 1:
            return []
        if st.get("header") or st.get("no_header"):
            return []
        if prep_dir is not None and run is not None:
            rc, out = _run_diga(run, ["structure", str(el.ref), "--propose"])
            if rc == 0 and out.strip():
                pfile = prep_dir / f"p{el.ref.page}_{el.ref.element}_structure.txt"
                pfile.write_text(out, encoding="utf-8")
                raw_lines = [ln for ln in out.splitlines() if ln.strip()]
                n_lines = sum(1 for ln in raw_lines if not ln.strip().startswith("#"))
                hdr = f"structure `{el.ref}`: ready-to-apply proposal saved at `{pfile}` ({n_lines} directives; apply with `structure {el.ref} --apply {pfile} --seen \"…\"`, which also refreshes header boxes):"
                if len(raw_lines) <= 55:
                    return [hdr, "```", *raw_lines, "```"]
                return [hdr + f" (read `{pfile}` to inspect)"]
        return [f"structure {el.ref}: header not recorded yet; run `dig-a structure {el.ref} --propose` (check against print, then `--apply --seen \"…\"`)"]
    except Exception:          # noqa: BLE001
        return []


def _footnote_warnings(els: list, keyed_items: list[tuple[str, str, str]]) -> list[str]:
    """Flag likely reader mistakes in a page's footnotes element before the worker starts."""
    from . import marks
    warns: list[str] = []
    fn_els = [el for el in els if el.ref.element == "footnotes" and not el.state().get("retired") and el.state().get("rows")]
    if not fn_els:
        return warns
    page_fn_nums: set[str] = set()
    for el in fn_els:
        st = el.state()
        nums: list[int] = []
        placeholders: list[str] = []
        for rid, cells in (st.get("rows") or {}).items():
            k = str(cells.get("key") or cells.get("mark") or "").strip()
            if k.lower() in ("key", "mark"):
                placeholders.append(f"{rid}/key={k!r}")
            for col_name in ("text", "text_fr", "text_en"):
                tv = str(cells.get(col_name) or "").strip()
                if tv.lower() == col_name:
                    placeholders.append(f"{rid}/{col_name}={tv!r}")
            ts = marks.tokens(k)
            if len(ts) == 1 and ts[0].isdigit():
                nums.append(int(ts[0]))
                page_fn_nums.add(ts[0])
            else:
                for t in ts:
                    if t.isdigit():
                        page_fn_nums.add(t)
        if placeholders:
            warns.append(f"WARNING `{el.ref}` holds template placeholder text ({', '.join(placeholders[:6])}): check against the footnotes crop and reread or fix.")
        if len(nums) >= 2 and any(b <= a for a, b in zip(nums, nums[1:])):
            warns.append(f"WARNING `{el.ref}` numeric keys are out of order or duplicated ({nums}): verify every key against the footnotes crop.")
    if page_fn_nums and keyed_items:
        missing_nums: list[str] = []
        for cell_ref, k, _v in keyed_items:
            for t in marks.tokens(k):
                if t.isdigit() and t not in page_fn_nums and t not in missing_nums:
                    missing_nums.append(t)
        if missing_nums:
            warns.append(f"WARNING table cells cite numeric footnote key(s) {', '.join(missing_nums)} not present in this page's footnotes ({sorted(page_fn_nums, key=int)}): check both the 450 dpi key sheet and the footnotes crop (may be a misread digit or a note on a neighbouring page).")
    return warns


def _aux_contents_summary(els: list, main_tables: list) -> list[str]:
    """Inline compact row previews of small auxiliary elements so workers avoid extra `show` calls."""
    main_refs = {str(e.ref) for e in main_tables}
    lines: list[str] = []
    for el in els:
        if str(el.ref) in main_refs:
            continue
        st = el.state()
        if st.get("retired") or not st.get("base"):
            continue
        rows = st.get("rows") or {}
        if not rows or len(rows) > 15:
            continue
        cols = [c["id"] for c in st.get("columns") or []]
        lines.append(f"### `{el.ref}` ({len(rows)} rows)")
        for rid, cells in rows.items():
            parts = []
            for cid in cols:
                v = str(cells.get(cid) or "").strip().replace("\n", " ")
                if v:
                    parts.append(f"{cid}={v[:75]!r}")
            lines.append(f"- {rid}: " + " | ".join(parts))
    return lines


def _member_range(members: list, axis: str | None = None) -> str:
    """Format a sum's member list into compact consecutive ranges."""
    items = [str(m) for m in members if str(m or "").strip()]
    if not items:
        return ""
    runs: list[list[str]] = []
    for it in items:
        m = re.fullmatch(r"([a-z]+)(\d+)", it)
        p = re.fullmatch(r"([a-z]+)(\d+)", runs[-1][-1]) if runs else None
        if m and p and m.group(1) == p.group(1) and len(m.group(2)) == len(p.group(2)) and int(m.group(2)) == int(p.group(2)) + 1:
            runs[-1].append(it)
        else:
            runs.append([it])
    if len(runs) <= 6:
        return ", ".join(g[0] if len(g) == 1 else f"{g[0]}..{g[-1]}" for g in runs)
    unit = "cols" if axis == "columns" else "items"
    return f"{items[0]}..{items[-1]} ({len(items)} {unit})"


def _open_issues_summary(els: list) -> list[str]:
    lines: list[str] = []
    for el in els:
        st = el.state()
        if st.get("retired") or not st.get("base"):
            continue
        opens = [i for i in el.open_issues() if not i.get("decision")]
        if not opens:
            continue
        lines.append(f"### `{el.ref}` ({len(opens)} open issues)")
        for i in opens[:60]:
            r, c = i.get("row") or "", i.get("col") or ""
            loc = f"{r}/{c}" if r and c else (r or "table")
            row_cells = (st["rows"].get(r) or {}) if r else {}
            stored = str(row_cells.get(c) or "") if r and c else ""
            lbl = _row_label(st, r, c) if r else ""
            d = i.get("detail") or {}
            fl = i.get("first_look") or d.get("first_look") or {}
            read = fl.get("read") or {}
            bits = []
            if stored:
                bits.append(f"stored={stored!r}")
            if read:
                bits.append("crop=" + " ".join(f"{k}:{v!r}" for k, v in read.items()))
            elif d.get("token"):
                bits.append(f"ocr={d['token']!r}")
            if isinstance(d.get("sum"), (int, float)) and isinstance(d.get("printed"), (int, float)):
                bits.append(f"sum={d['sum']} vs printed={d['printed']}")
            elif not read:
                rs = str(i.get("reason") or "").replace("\n", " ")[:110]
                if rs:
                    bits.append(rs)
            if i.get("found_by") in ("check:sum", "check:mean") and isinstance(d.get("members"), list) and d["members"]:
                m_spec = _member_range(d["members"], d.get("axis"))
                if m_spec:
                    if d.get("member_col") and d["member_col"] != c:
                        m_spec += f" in {d['member_col']}"
                    bits.append(f"members={m_spec}")
            lbl_s = f" ({lbl})" if lbl else ""
            lines.append(f"- {i['id']} {loc}{lbl_s} [{i.get('found_by') or 'issue'}]: " + " | ".join(bits))
        if len(opens) > 60:
            lines.append(f"- … ({len(opens) - 60} more; run `dig-a issues {el.ref}`)")
    return lines


def _unboxed_ocr_hints(slug: str, page: int, els: list, prep_dir: Path) -> list[str]:
    """Provide OCR token boxes for elements with unboxed cells (inline when <=6 missing, file when >6)."""
    toks = words.tokens(slug, page) or []
    if not toks:
        return []
    out: list[str] = []
    for el in els:
        st = el.state()
        if st.get("retired") or not st.get("base") or not st.get("rows"):
            continue
        try:
            pl = pin.placement(el)
        except Exception:          # noqa: BLE001
            continue
        missing = pl.get("missing") or []
        if not missing:
            continue
        rbox = None
        try:
            rbox = el.reading(st["base"]).get("box")
        except Exception:          # noqa: BLE001
            pass
        y0, y1 = (rbox[1] - 15, rbox[3] + 15) if rbox else (540, 1000) if el.ref.element == "footnotes" else (0, 260) if el.ref.element == "head" else (0, 1000)
        band = [t for t in toks if t.get("box") and y0 <= (t["box"][1] + t["box"][3]) / 2 <= y1]
        if not band:
            continue
        by_line: dict[int, list[dict]] = {}
        for t in band:
            by_line.setdefault(round(t["box"][1] / 9), []).append(t)
        lines = [f"# OCR tokens & permille boxes for {el.ref} (y={int(y0)}..{int(y1)})"]
        for _k, row_toks in sorted(by_line.items()):
            row_toks.sort(key=lambda t: t["box"][0])
            ly0 = min(t["box"][1] for t in row_toks)
            ly1 = max(t["box"][3] for t in row_toks)
            parts = [f"[{round(t['box'][0])},{round(t['box'][2])}] {t['text']}" for t in row_toks]
            lines.append(f"y={ly0:.0f}..{ly1:.0f}: " + " | ".join(parts))
        if len(missing) <= 10 and len(lines) <= 32:
            out.append(f"unboxed cells in `{el.ref}` ({', '.join(missing)}) — OCR line boxes:")
            for ln in lines[1:]:
                out.append(f"  {ln}")
        elif len(missing) >= 1:
            f = prep_dir / f"p{page}_{el.ref.element}_ocr.txt"
            f.write_text("\n".join(lines) + "\n", encoding="utf-8")
            out.append(f"unboxed OCR reference lines for `{el.ref}` ({len(missing)} missing cells): plain-text coordinates saved at `{f}` "
                       "(NOT `--from-file` JSON; write a JSON array `[{\"row\":\"r001\",\"col\":\"key\",\"box\":[x0,y0,x1,y1]}]` to a separate .json file for `pin REF --from-file`)")
    return out


def _auto_unplace_head_parts(el, st: dict, slug: str, page: int, by: str) -> int:
    """Mark non-printed metadata `part` cells in a `head` table as unplaced when absent from page OCR."""
    if el.ref.element != "head" or st.get("kind") != "table":
        return 0
    col_ids = [c["id"] for c in st.get("columns") or []]
    if "part" not in col_ids or len(col_ids) != 2:
        return 0
    top_toks = _page_top_text(slug, page, y_max=260.0)
    already = pin.unplaced_reasons(el, st)
    hand = pin.agent_boxes(el, st)
    n = 0
    for rid, cells in st.get("rows", {}).items():
        val = str(cells.get("part") or "").strip().lower()
        if not val or val not in HEAD_META_VALUES:
            continue
        if (rid, "part") in already or (rid, "part") in hand:
            continue
        if val in top_toks and "_" not in val:
            continue
        try:
            pin.set_unplaced(el, rid, "part", "metadata role label from head reading, not printed on page", by)
            n += 1
        except lib.DigaError:
            pass
    return n


def _partition_coverage(unheld: list[dict], first_row_y: float | None) -> tuple[list[dict], list[dict]]:
    """Split unheld coverage lines into header-zone (y < first_row_y) vs body/margin lines."""
    if first_row_y is None:
        return [], list(unheld)
    header_lines = [u for u in unheld if float(u.get("y", 9999)) < first_row_y]
    body_lines = [u for u in unheld if float(u.get("y", 9999)) >= first_row_y]
    return header_lines, body_lines


def _coverage_summary(slug: str, page: int, first_row_y: float | None = None, needs_structure: bool = False) -> list[str]:
    try:
        cov = coverage.page_cached(slug, page)
        if not cov.get("available"):
            return []
        unheld, _done = coverage.answered(slug, cov)
        if not unheld:
            return []
        header_lines, body_lines = _partition_coverage(unheld, first_row_y)
        us = coverage.holders(slug, page)["units"]
        lines: list[str] = []
        if header_lines:
            note = ("re-check automatically after `structure --apply`; do NOT manually `looked` before applying structure"
                    if needs_structure else "above first body row")
            lines.append(f"coverage pdf {page} — header-zone (y < {first_row_y:.0f}‰; {len(header_lines)} line{'s' if len(header_lines) != 1 else ''}, {note}):")
            for u in header_lines[:15]:
                hint = coverage.standing_hint(slug, cov, u, us)
                lines.append(f"  [{u['key']}] y≈{u['y']}‰ '{u['text'][:70]}'" + (f" ({hint})" if hint else ""))
            if len(header_lines) > 15:
                lines.append(f"  … ({len(header_lines) - 15} more header-zone lines)")
        if body_lines:
            hdr = (f"coverage pdf {page} — body/margin lines (y >= {first_row_y:.0f}‰; {len(body_lines)} line{'s' if len(body_lines) != 1 else ''}):"
                   if first_row_y is not None else f"coverage pdf {page}: {len(body_lines)} unheld printed lines:")
            lines.append(hdr)
            for u in body_lines[:20]:
                hint = coverage.standing_hint(slug, cov, u, us)
                lines.append(f"  [{u['key']}] y≈{u['y']}‰ '{u['text'][:70]}'" + (f" ({hint})" if hint else ""))
            if len(body_lines) > 20:
                lines.append(f"  … ({len(body_lines) - 20} more body/margin lines; run `dig-a coverage {slug}/p{page}`)")
        return lines
    except Exception:          # noqa: BLE001
        return []


def _neighbor_context(slug: str, page: int, mp: list | None = None) -> list[str]:
    """Inline compact context from the previous page (name, part, and overlapping map items)."""
    if page <= 1:
        return []
    prev_page = page - 1
    prev_els = sorted(
        (e for e in element.all_elements(slug, pages={prev_page}) if not e.state().get("retired") and e.state().get("base")),
        key=lambda e: e.ref.element,
    )
    prev_items: list[str] = []
    for el in prev_els:
        st = el.state()
        raw_nm = st.get("name")
        nm = raw_nm.get("text") if isinstance(raw_nm, dict) else raw_nm
        part = I.part_of(el)
        if not nm and not part:
            continue
        p_str = f"{part['item']} ({part.get('role') or '?'})" if isinstance(part, dict) and part.get("item") else str(part or None)
        prev_items.append(f"`{el.ref}` name={nm!r} part={p_str}")
    if not prev_items:
        return []
    lines = [f"- Elements on pdf {prev_page}: " + "; ".join(prev_items[:4])]
    try:
        items_map = mp if mp is not None else lib.read_map(slug)
    except Exception:          # noqa: BLE001
        items_map = []
    window = {prev_page, page, page + 1}
    near = [m for m in items_map if set(m.get("pdf_pages") or ()) & window]
    if near:
        m_strs: list[str] = []
        for m in near[:4]:
            pp = sorted(m.get("pdf_pages") or [])
            pr = f"p{pp[0]}-p{pp[-1]}" if len(pp) > 1 else (f"p{pp[0]}" if pp else "")
            lbl = f" #{m['label']}" if m.get("label") else ""
            title = str(m.get("title") or "").strip()[:55]
            m_strs.append(f"{m.get('id')} ({m.get('kind')}{lbl}, {pr}): {title}")
        lines.append(f"- Map items overlapping p{prev_page}-p{page + 1}: " + "; ".join(m_strs))
    return lines


def _box_fix_hints(els: list, slug: str, page: int, unit: dict) -> list[str]:
    """Inline copy-pasteable boxrules or suspect box fix commands for any flagged cell."""
    from . import boxrules as BR
    lines: list[str] = []
    page_by_rules = H.box_rules_on(slug, unit, True, page)
    for el in els:
        st = el.state()
        if st.get("retired") or not st.get("base") or not st.get("rows") or I.working(el, st):
            continue
        side = pin.load(el, st)
        by_rules = page_by_rules or H._diga_suite_box_rules_ready(el, st, side)
        if by_rules:
            try:
                ask = BR.asked(el)
            except Exception:          # noqa: BLE001
                continue
            for (r, k) in sorted(ask.get("not_a_box") or {})[:8]:
                lines.append(f"- `{el.ref}/{r}/{k}` (estimated): `pin {el.ref}/{r}/{k} --auto --fit` (or `--box X0 Y0 X1 Y1 --fit`)")
            flagged = sorted((ask.get("flagged") or {}).items())
            if flagged:
                lines.append(f"- `{el.ref}` ({len(flagged)} boxrules-flagged): run `pin {el.ref} --sheet`, Read it, then fix or confirm:")
                for (r, k), whys in flagged[:10]:
                    why_s = ", ".join(n.replace("_", " ") for n, _ in whys)
                    lines.append(f"  - `{r}/{k}` ({why_s}): `pin {el.ref}/{r}/{k} --box X0 Y0 X1 Y1 --fit` OR `pin {el.ref}/{r}/{k} --right \"what crop shows\"`")
            try:
                pl = pin.placement(el)
                body = {f"{r}/{k}" for r, k in BR.current_parts(el, st)}
                rest = [x for x in (pl.get("suspect") or []) if x.split(" (", 1)[0] not in body]
            except Exception:          # noqa: BLE001
                rest = []
            for s in rest[:6]:
                m = re.match(r"^(r\d+|header)/([^ ]+)\s+\((.*)\)$", s, re.S)
                if m:
                    r, k, why = m.group(1), m.group(2), m.group(3)[:80]
                    fit_s = "" if r == "header" else " --fit"
                    lines.append(f"- `{el.ref}/{r}/{k}` ({why}): `pin {el.ref}/{r}/{k} --box X0 Y0 X1 Y1{fit_s}`")
        else:
            try:
                pl = pin.placement(el)
            except Exception:          # noqa: BLE001
                continue
            for s in (pl.get("suspect") or [])[:10]:
                m = re.match(r"^(r\d+|header)/([^ ]+)\s+\((.*)\)$", s, re.S)
                if m:
                    r, k, why = m.group(1), m.group(2), m.group(3)[:80]
                    fit_s = "" if r == "header" else " --fit"
                    lines.append(f"- `{el.ref}/{r}/{k}` ({why}): `pin {el.ref}/{r}/{k} --box X0 Y0 X1 Y1{fit_s}` (or confirm via `--from-file` with `\"confirmed\"`)")
                else:
                    lines.append(f"- `{el.ref}`: {s[:120]}")
    return lines


def _should_pre_read_local_blocks(
    slug: str,
    page: int,
    els: list,
    pcfg: dict,
    layout_summary: dict | None = None,
) -> bool:
    """Whether a page with diga-suite table(s) should pre-read local text --blocks."""
    if not pcfg.get("pre_read", True) or not pcfg.get("pre_blocks", True):
        return False
    if not readers.is_custom(readers.default_reader("text")):
        return False
    try:
        from .models import diga_bridge
        if not diga_bridge._vlm_server_live():
            return False
    except Exception:          # noqa: BLE001
        return False
    if element.Element(lib.Ref(slug, page, "text")).exists() or element.Element(lib.Ref(slug, page, "build")).exists():
        return False
    live = [e for e in els if not e.state().get("retired") and e.state().get("base")]
    if not live or any(_is_blocks_element(e, e.state()) for e in live):
        return False
    tables = [e for e in live if e.state().get("kind") == "table" and e.ref.element not in ("head", "footnotes", "contents")]
    has_suite = False
    for el in tables:
        st = el.state()
        ev = pin.reading_evidence(el, st)
        side = pin.load(el, st)
        if str(ev.get("reader") or "").startswith("diga-suite") or "diga-suite" in ((side or {}).get("engines") or ()):
            has_suite = True
            break
    if not has_suite:
        return False
    if len(live) >= 2 or any(e.ref.element in ("head", "footnotes") for e in live):
        return True
    if layout_summary:
        counts = layout_summary.get("counts") or {}
        if (
            int(counts.get("heading") or 0)
            + int(counts.get("footnote") or 0)
            + int(counts.get("paragraph") or 0)
            + int(counts.get("figure") or 0)
        ) > 0:
            return True
    try:
        cov = coverage.page_cached(slug, page)
        if not cov.get("available"):
            return False
        unheld, _ = coverage.answered(slug, cov)
        first_y = _table_first_row_y(tables, agg="min")
        _, unheld_body = _partition_coverage(unheld, first_y)
        return len(unheld_body) >= 3
    except Exception:          # noqa: BLE001
        return False


def _unitprep_layout_enabled() -> bool:
    """Return True when local DigaLayoutNet auto-discovery is enabled and weights are installed."""
    if os.environ.get("DIGA_UNITPREP_LAYOUT", "1").strip().lower() in ("0", "false", "off", "no"):
        return False
    try:
        from .models import diga_bridge
        return bool(diga_bridge.layout_available())
    except Exception:          # noqa: BLE001
        return False


def _box_iou(a: list[float], b: list[float]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    if inter <= 0.0:
        return 0.0
    ua = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    ub = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    denom = ua + ub - inter
    return inter / denom if denom > 1e-6 else 0.0


def _are_side_by_side(a: list[float], b: list[float]) -> bool:
    """Return True when two boxes share most of their vertical span without overlapping horizontally."""
    ah = max(1e-6, a[3] - a[1])
    bh = max(1e-6, b[3] - b[1])
    aw = max(1e-6, a[2] - a[0])
    bw = max(1e-6, b[2] - b[0])
    v_overlap = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    h_overlap = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    return (v_overlap / min(ah, bh)) >= 0.50 and (h_overlap / min(aw, bw)) < 0.30


def _filter_and_sort_tables(
    regions: list[dict],
    *,
    min_score: float = 0.45,
    min_area_frac: float = 0.02,
    iou_thresh: float = 0.50,
) -> list[dict]:
    """Filter detected table regions by score and area, drop overlapping duplicates, and sort in reading order."""
    min_area = float(min_area_frac) * 1_000_000.0
    cands: list[dict] = []
    for r in regions:
        if str(r.get("label") or "").strip().lower() != "table":
            continue
        try:
            score = float(r.get("score") or 0.0)
        except (TypeError, ValueError):
            continue
        if score < min_score:
            continue
        box = r.get("box")
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            continue
        x0, y0, x1, y1 = (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
        if x1 <= x0 or y1 <= y0 or (x1 - x0) * (y1 - y0) < min_area:
            continue
        cands.append({**r, "score": score, "box": [x0, y0, x1, y1]})

    cands.sort(key=lambda r: r["score"], reverse=True)
    kept: list[dict] = []
    for cand in cands:
        cb = cand["box"]
        ca = (cb[2] - cb[0]) * (cb[3] - cb[1])
        dup = False
        for prev in kept:
            pb = prev["box"]
            if _box_iou(cb, pb) >= iou_thresh:
                dup = True
                break
            ix0, iy0 = max(cb[0], pb[0]), max(cb[1], pb[1])
            ix1, iy1 = min(cb[2], pb[2]), min(cb[3], pb[3])
            inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
            pa = (pb[2] - pb[0]) * (pb[3] - pb[1])
            if inter / max(1e-6, min(ca, pa)) >= 0.75:
                dup = True
                break
        if not dup:
            kept.append(cand)

    if len(kept) <= 1:
        return kept

    kept.sort(key=lambda r: (r["box"][1], r["box"][0]))
    bands: list[list[dict]] = []
    for reg in kept:
        placed = False
        for band in bands:
            if all(_are_side_by_side(reg["box"], member["box"]) for member in band):
                band.append(reg)
                placed = True
                break
        if not placed:
            bands.append([reg])
    bands.sort(key=lambda b: min(r["box"][1] for r in b))
    ordered: list[dict] = []
    for band in bands:
        band.sort(key=lambda r: (r["box"][0], r["box"][1]))
        ordered.extend(band)
    return ordered


def _pad_box(box: list[float], pad: float = 15.0) -> list[int]:
    """Pad a permille [x0, y0, x1, y1] box by `pad` permille, clamped to [0, 1000]."""
    return [
        max(0, int(round(float(box[0]) - pad))),
        max(0, int(round(float(box[1]) - pad))),
        min(1000, int(round(float(box[2]) + pad))),
        min(1000, int(round(float(box[3]) + pad))),
    ]


def _pad_multi_table_box(box: list[float], peer_boxes: list[list[float]], pad: float = 15.0) -> list[int]:
    """Pad a multi-table region box, keeping full page width when no peer table sits side-by-side."""
    padded = _pad_box(box, pad=pad)
    has_horizontal_peer = any(
        other is not box and _are_side_by_side(box, other)
        for other in peer_boxes
    )
    if not has_horizontal_peer:
        padded[0] = 0
        padded[2] = 1000
    return padded


def _layout_summary(res: dict) -> dict:
    """Compact per-class region and text-line summary of a DigaLayoutNet detection result."""
    regs = res.get("regions") or []
    counts: dict[str, int] = {}
    for r in regs:
        lbl = str(r.get("label") or "").strip().lower()
        if lbl:
            counts[lbl] = counts.get(lbl, 0) + 1
    return {
        "model": str(res.get("model") or "diga-layout"),
        "regions": len(regs),
        "lines": len(res.get("lines") or []),
        "counts": counts,
        "tables": counts.get("table", 0),
        "headings": counts.get("heading", 0),
        "running_heads": counts.get("running_head", 0),
        "footnotes": counts.get("footnote", 0),
        "paragraphs": counts.get("paragraph", 0),
        "figures": counts.get("figure", 0),
    }


def _book_uses_left_right(slug: str, target_pages: set[int]) -> bool:
    """Return True when nearby pages in the book name side-by-side tables `left` and `right`."""
    pdir = lib.source_dir(slug) / "pages"
    if not pdir.is_dir():
        return False
    min_pg = min(target_pages) if target_pages else 999999
    all_dirs = sorted(
        ((int(d.name), d) for d in pdir.iterdir() if d.is_dir() and d.name.isdigit() and int(d.name) not in target_pages),
        key=lambda x: (0 if x[0] < min_pg else 1, abs(x[0] - min_pg)),
    )
    return any(
        (d / "left" / "events.jsonl").is_file() and (d / "right" / "events.jsonl").is_file()
        for _pg, d in all_dirs[:12]
    )


def _assign_multi_table_names(
    slug: str,
    page: int,
    table_regs: list[dict],
    target_pages: set[int],
) -> list[tuple[str, dict]]:
    """Assign distinct reading-order element names (left/right when matching book habit, else t01, t02, ...)."""
    used = {e.ref.element for e in element.all_elements(slug, pages={page}, retired=True)}
    if (
        len(table_regs) == 2
        and _are_side_by_side(table_regs[0]["box"], table_regs[1]["box"])
        and _book_uses_left_right(slug, target_pages)
        and "left" not in used
        and "right" not in used
    ):
        return [("left", table_regs[0]), ("right", table_regs[1])]
    n = max([int(m.group(1)) for u in used for m in [re.fullmatch(r"t(\d+)", u)] if m] or [0]) + 1
    out: list[tuple[str, dict]] = []
    for reg in table_regs:
        nm = f"t{n:02d}"
        while nm in used:
            n += 1
            nm = f"t{n:02d}"
        used.add(nm)
        n += 1
        out.append((nm, reg))
    return out


def _has_region_split(el) -> bool:
    st = el.state()
    base = st.get("base")
    if not base:
        return False
    try:
        rd = el.reading(base)
    except Exception:          # noqa: BLE001
        return False
    box = rd.get("box") or (rd.get("method") or {}).get("box")
    return bool(box and len(box) == 4)


def _element_content_box(el) -> list[float] | None:
    """Bounding box enclosing an element's pinned or reading cell boxes, or None when unboxed."""
    st = el.state()
    xs0: list[float] = []
    ys0: list[float] = []
    xs1: list[float] = []
    ys1: list[float] = []
    side = pin.load(el, st)
    if side and not side.get("stale"):
        for c in side.get("cells") or []:
            b = c.get("box")
            if b and len(b) == 4 and c.get("status") != "blank" and c.get("how") in pin.BOXED:
                xs0.append(float(b[0]))
                ys0.append(float(b[1]))
                xs1.append(float(b[2]))
                ys1.append(float(b[3]))
    if not xs0:
        for b in (pin.reading_cell_boxes(el, st) or {}).values():
            if b and len(b) == 4:
                xs0.append(float(b[0]))
                ys0.append(float(b[1]))
                xs1.append(float(b[2]))
                ys1.append(float(b[3]))
    if not xs0:
        return None
    return [min(xs0), min(ys0), max(xs1), max(ys1)]


def _box_covers_region(ex_box: list[float], reg_box: list[float]) -> bool:
    ix0, iy0 = max(ex_box[0], reg_box[0]), max(ex_box[1], reg_box[1])
    ix1, iy1 = min(ex_box[2], reg_box[2]), min(ex_box[3], reg_box[3])
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    if inter <= 0.0:
        return False
    reg_area = max(1e-6, (reg_box[2] - reg_box[0]) * (reg_box[3] - reg_box[1]))
    return (inter / reg_area) >= 0.45 or _box_iou(ex_box, reg_box) >= 0.35


def _discover_page_layouts(
    slug: str,
    pages: list[int],
    unit: dict,
    h: dict,
    times: int,
    say=lambda *a: None,
) -> tuple[dict[int, dict], list[tuple]]:
    """Run DigaLayoutNet on pages without split tables and return (page_summaries, multi_table_jobs)."""
    from .models import diga_bridge

    page_layouts: dict[int, dict] = {}
    multi_jobs: list[tuple] = []
    target_set = set(pages)

    for p in pages:
        existing_tbls = [
            e for e in element.all_elements(slug, pages={p})
            if not e.state().get("retired")
            and e.state().get("kind") == "table"
            and not pin.text_like(e, e.state())
            and e.ref.element not in ("head", "footnotes", "contents")
        ]
        if len(existing_tbls) >= 2:
            continue
        if len(existing_tbls) == 1 and _has_region_split(existing_tbls[0]):
            continue
        try:
            res = diga_bridge.detect_layout(slug, p, dpi=150)
        except Exception:          # noqa: BLE001
            continue
        if not isinstance(res, dict) or "error" in res:
            continue
        try:
            if words.load_layout(slug, p) is None:
                words.save_layout_result(
                    slug,
                    p,
                    res,
                    model=str(res.get("model") or "diga-layout"),
                    dpi=150,
                    device="gpu" if words.has_gpu() else "cpu",
                    runtime="diga-layout",
                )
        except Exception:          # noqa: BLE001
            pass

        summary = _layout_summary(res)
        table_regs = _filter_and_sort_tables(res.get("regions") or [], min_score=0.45, min_area_frac=0.02)
        if len(table_regs) >= 2:
            if not existing_tbls:
                named = _assign_multi_table_names(slug, p, table_regs, target_set)
            else:
                ex_box = _element_content_box(existing_tbls[0])
                uncovered = (
                    [r for r in table_regs if not _box_covers_region(ex_box, r["box"])]
                    if ex_box is not None
                    else []
                )
                named = _assign_multi_table_names(slug, p, uncovered, target_set) if uncovered else []
            discovered: list[dict] = []
            peer_boxes = [r["box"] for r in table_regs]
            for nm, reg in named:
                padded = _pad_multi_table_box(reg["box"], peer_boxes, pad=15.0)
                hint = select_table_hint(slug, p, {**unit, "element": nm}, h)
                multi_jobs.append((p, nm, "table", hint, times, padded))
                discovered.append({"element": nm, "box": padded, "score": round(float(reg["score"]), 4)})
            if discovered:
                summary["discovered_tables"] = discovered
        page_layouts[p] = summary

    if multi_jobs:
        n_pages = len({j[0] for j in multi_jobs})
        say(f"  unit prep: layout discovered {len(multi_jobs)} table region(s) across {n_pages} multi-table page(s)")
    return page_layouts, multi_jobs


def _pin_and_meta_pages(slug: str, pages: list[int], mp: list, by: str) -> dict[int, dict]:
    """Pin, auto-name, and auto-part pages sequentially in-process so pin's global CropReader never races across threads."""
    out: dict[int, dict] = {}
    try:
        for page in pages:
            st_p = {"pinned": 0, "named": [], "parted": []}
            els = [e for e in element.all_elements(slug, pages={page}) if not e.state().get("retired")]
            els.sort(key=lambda e: (1 if e.ref.element in ("build", "text") or e.state().get("blocks") else 0, e.ref.element))
            has_words = words.load_words(slug, page) is not None
            for el in els:
                st = el.state()
                if not st.get("rows") or not st.get("base"):
                    continue
                side = pin.load(el, st)
                if side is None or side.get("stale"):
                    try:
                        if not pin.text_like(el, st) and st["kind"] == "table":
                            ev = pin.reading_evidence(el, st)
                            if ev["has_cell_boxes"] and (ev["boxes_reliable"] or not has_words):
                                pin.pin_from_reading(el, by=by, st=st)
                                st_p["pinned"] += 1
                            elif has_words:
                                pin.pin_element(el, by=by)
                                st_p["pinned"] += 1
                        elif has_words:
                            if pin.text_like(el, st):
                                pin.pin_text(el, by=by)
                            else:
                                from . import lines as _L
                                _L.pin_lines(el, by=by)
                            st_p["pinned"] += 1
                    except Exception:          # noqa: BLE001
                        pass
                if has_words and el.ref.element == "head":
                    _auto_unplace_head_parts(el, el.state(), slug, page, by)
            st_p["named"] = auto_name_page(slug, page, els, mp, by)
            st_p["parted"] = auto_part_page(slug, page, els, mp, by)
            out[page] = st_p
    finally:
        pin.close_reader()
    return out


def _check_and_settle_page(slug: str, page: int, by: str, run: dict) -> tuple[dict, list, list]:
    """Run check and zero-edit bulk_settle on one page's tables via isolated subprocesses."""
    t0 = time.time()
    stats = {"checked": 0, "settled": 0, "first_looked": 0}
    els = [e for e in element.all_elements(slug, pages={page}) if not e.state().get("retired")]
    tables = [e for e in els if e.state().get("kind") == "table" and e.state().get("base")
              and e.ref.element not in ("head", "footnotes", "contents")]
    skipped_tables = []
    for el in tables:
        rc, _ = _run_diga(run, ["check", str(el.ref)], by=by)
        if rc == 0:
            stats["checked"] += 1
        from . import runner
        bs = runner.bulk_settle(run, str(el.ref))
        stats["settled"] += int(bs.get("settled") or 0) + int(bs.get("restored") or 0)
        if bs.get("would_correct"):
            skipped_tables.append(el)
    stats["sec"] = round(time.time() - t0, 1)
    return stats, tables, skipped_tables


def _apply_zero_edit_stands(tables: list, by: str) -> dict[int, int]:
    """Close or restore arithmetic-settled doubts without modifying any cell value."""
    from . import aligned, cli
    settled_by_page: dict[int, int] = {}
    for el in tables:
        try:
            st = el.state()
            if st.get("kind") != "table" or not st.get("rows"):
                continue
            plan = reconcile.plan(el, st)
            stands = [x for x in (plan.get("stands") or []) if x.get("act") in ("close", "restore")]
            for x in stands:
                try:
                    cli._settle_one(el, x, by)
                    settled_by_page[el.ref.page] = settled_by_page.get(el.ref.page, 0) + 1
                except lib.DigaError:
                    pass
            if stands:
                aligned._CELLS.clear()
        except Exception:          # noqa: BLE001
            pass
    return settled_by_page


_VERIFY_LOCK = threading.Lock()


def _packet_for_page(slug: str, page: int, unit: dict, h: dict, run: dict, prep_dir: Path, cfg: dict,
                     base_stats: dict, mp: list | None = None) -> dict:
    t0 = time.time()
    els = [e for e in element.all_elements(slug, pages={page}) if not e.state().get("retired")]
    tables = [e for e in els if e.state().get("kind") == "table" and e.state().get("base")
              and e.ref.element not in ("head", "footnotes", "contents")]
    struct_tables = [
        el for el in tables
        if len(el.state().get("columns") or []) > 1
        and not el.state().get("header")
        and not el.state().get("no_header")
    ]
    first_row_y = _table_first_row_y(tables, agg="min")
    page_unit = {**unit, "pages": [page]}
    struct_ex = cf.ThreadPoolExecutor(max_workers=max(1, len(tables))) if tables else None
    struct_futs = {str(el.ref): struct_ex.submit(_structure_summary, el, prep_dir, run) for el in tables} if struct_ex else {}
    try:
        try:
            with _VERIFY_LOCK:
                problems = H.verify(slug, page_unit, h, fresh=True)
        except Exception as e:          # noqa: BLE001
            problems = [f"verify error: {e}"]

        prep_errors: list[str] = []
        rec_plans = {str(el.ref): _reconcile_plan(el, errors=prep_errors) for el in tables}
        glyph_hits: list[dict] = []
        if tables:
            try:
                from . import glyphs as _GL
                if _GL.usable(slug):
                    sw = _GL.sweep(slug, pages={page})
                    glyph_hits = list(sw.get("cells") or [])[:25]
            except Exception:          # noqa: BLE001
                pass
        imgs = {}
        keyed_items, total_keyed = _collect_keyed_cells(els)
        suite_items = _suite_disagreements(els)
        fn_el = next((el for el in els if el.ref.element == "footnotes" and not el.state().get("retired") and el.state().get("base")), None)
        include_cells = _needs_cells_overlay(problems)
        head_box: list[int] | None = None
        if not include_cells and struct_tables:
            head_y = _table_first_row_y(struct_tables, agg="max")
            if head_y is not None:
                head_box = [0, 0, 1000, min(1000, int(round(head_y)) + 25)]
        if cfg.get("pre_sheets", True):
            eye_cells = _collect_eye_cells(slug, page, els, problems, rec_plans=rec_plans, suite_items=suite_items)
            for gh in glyph_hits:
                c_ref = gh.get("cell")
                if c_ref and c_ref not in eye_cells and len(eye_cells) < MAX_CROP_CELLS:
                    eye_cells.append(c_ref)
            imgs = _render_page_images(
                slug, page, eye_cells, prep_dir, run,
                key_cells=[r for r, _, _ in keyed_items],
                footnotes_ref=str(fn_el.ref) if fn_el is not None else None,
                include_cells=include_cells,
                head_box=head_box,
            )
        struct_lines = {k: f.result() for k, f in struct_futs.items()}
    finally:
        if struct_ex is not None:
            struct_ex.shutdown(wait=False)

    all_suite = bool(tables)
    all_reliable = bool(tables)
    for el in tables:
        ev = pin.reading_evidence(el, el.state())
        if not str(ev.get("reader") or "").startswith("diga-suite"):
            all_suite = False
        if not ev.get("boxes_reliable"):
            all_reliable = False

    pkt = [f"# Pre-prepared state for {slug} pdf {page} (unit {unit['id']})", ""]
    if els:
        pkt.append("## Elements already on this page")
        for el in els:
            st = el.state()
            side = pin.load(el, st) if st.get("rows") else None
            pinfo = (f"pinned {side['counts']['boxed']}/{side['counts']['figures']}" if side and side.get("counts") and side["counts"].get("figures")
                     else "pinned" if side else "unpinned")
            pkt.append(f"- `{el.ref}` ({st['kind']}): {len(st['rows'])}x{len(st['columns'])}, v{st['version']}, "
                       f"{len(el.open_issues())} open doubts, {pinfo}, name={st.get('name')!r}, part={I.part_of(el)!r}")
    else:
        pkt.append("## Elements on this page: NONE YET (word OCR is ready; read the page according to the book's brief)")

    neighbor_lines = _neighbor_context(slug, page, mp=mp)
    if neighbor_lines:
        pkt += ["", f"## Neighbouring page context (pdf {page - 1})"] + neighbor_lines

    if imgs:
        pkt += ["", "## Pre-rendered images (already on disk; Read directly without running `dig-a view`)"]
        if imgs.get("cells_png"):
            pkt.append(f"- Page boxes overlay (for `--reviewed`): `{imgs['cells_png']}`")
        if imgs.get("head_png"):
            pkt.append(f"- Compact table header crop at 180 dpi (verify printed column headings for `structure --apply`): `{imgs['head_png']}`")
        if imgs.get("footnotes_png"):
            pkt.append(f"- Footnotes band at 300 dpi (verify every footnote key and text against print): `{imgs['footnotes_png']}`")
        for sh in imgs.get("crop_sheets") or []:
            pkt.append(f"- Contact sheet of {len(sh['cells'])} cells needing a look: `{sh['path']}`")
            pkt.append("  Cells in order: " + ", ".join(c.split("/", 2)[-1] for c in sh["cells"]))
        for sh in imgs.get("key_sheets") or []:
            pkt.append(f"- Keyed cells sheet ({len(sh['cells'])} raised marks/asterisks at 450 dpi — verify EVERY mark against print per the book's brief): `{sh['path']}`")

    if keyed_items:
        more_note = f" (first {len(keyed_items)} of {total_keyed}; check rest per brief)" if total_keyed > len(keyed_items) else ""
        pkt += ["", f"## Keyed cells ({total_keyed}{more_note}; fix misread `*` vs `^N^` or illegible `^?^` with `key`)"]
        pkt.append("  " + " | ".join(f"{r.split('/', 2)[-1]}:{k}({v})" for r, k, v in keyed_items))

    issue_lines = _open_issues_summary(els)
    if issue_lines:
        pkt += ["", "## Open issues (with close-crop reader evidence)"] + issue_lines

    if suite_items:
        pkt += ["", f"## DigaSuite disagreements to verify ({len(suite_items)}; top figure cells cropped in contact sheet)"]
        for it in suite_items[:12]:
            lbl_s = f" ({it['label']})" if it.get("label") else ""
            if it["how"] == "disputed_kept_vlm":
                pkt.append(f"- `{it['ref']}`{lbl_s}: stored={it['stored']!r}, DigaVLM={it['vlm']!r} vs DigaCell={it['cell']!r} (cell_conf={it['cell_conf']:.2f})")
            else:
                pkt.append(f"- `{it['ref']}`{lbl_s}: stored={it['stored']!r} (low confidence={it['conf']:.2f}, {it['how']})")

    if glyph_hits:
        pkt += ["", f"## Book's own digits disagreements ({len(glyph_hits)}; cropped in contact sheet — check against print)"]
        for gh in glyph_hits:
            pkt.append(f"- `{gh.get('cell')}`: stored={gh.get('table')!r} vs book's own digits={gh.get('reads')!r} ({gh.get('why') or 'sure'})")

    box_hints = _box_fix_hints(els, slug, page, page_unit)
    if box_hints:
        pkt += ["", "## Box fix hints"] + box_hints

    aux_lines = _aux_contents_summary(els, tables)
    fn_warns = _footnote_warnings(els, keyed_items)
    if aux_lines or fn_warns:
        pkt += ["", "## Aux element contents"] + fn_warns + aux_lines

    extras = []
    failing_sums = 0
    for el in tables:
        extras += _readings_summary(el)
        rp = rec_plans.get(str(el.ref))
        if rp:
            failing_sums += len(rp.get("sums") or []) + len(rp.get("blocks") or [])
        extras += _reconcile_summary(el, plan=rp)
        extras += struct_lines.get(str(el.ref)) or []
    extras += _unboxed_ocr_hints(slug, page, els, prep_dir)
    cov_lines = _coverage_summary(slug, page, first_row_y=first_row_y, needs_structure=bool(struct_tables))
    extras += cov_lines
    if extras:
        pkt += ["", "## Suggestions & coverage"] + extras

    shown_probs = [pr for pr in problems if not (issue_lines and pr.startswith("open issue ") and "has no suggestion:" in pr)]
    pkt += ["", f"## Remaining hand-in checks for pdf {page} ({len(problems)} total, {len(shown_probs)} non-issue)"]
    if shown_probs:
        for pr in shown_probs:
            if "printed lines no part holds" in pr:
                pr_lines = pr.splitlines()
                if cov_lines:
                    pr = pr_lines[0] + " (see partitioned header-zone vs body/margin lines in Suggestions & coverage above)"
                elif not tables and len(pr_lines) > 10:
                    pr = "\n".join(pr_lines[:10] + [f"      … ({len(pr_lines) - 10} more lines; read the table on this page first)"])
            pkt.append(f"- {pr}")
    elif not issue_lines:
        pkt.append("- None: pdf " + str(page) + " passes every hand-in check now.")
    else:
        pkt.append("- Only the open issues listed above remain on this page.")

    wf = [
        "",
        "## Page workflow",
        f"- Batch mutations via stdin chained with dry-run: `.venv/bin/dig-a do -q <<'EOF' ... EOF ; .venv/bin/dig-a harness done {slug} {unit['id']} --dry-run --pages {page}` (use `;` so dry-run still runs if one line fails; append `check REF` and `first-look REF` inside the batch after figure fixes).",
    ]
    if imgs.get("cells_png"):
        wf.append(f"- `p{page}_cells.png` already recorded every live element's view; include `pin REF --reviewed \"...\"` in your first batch for elements whose boxes you do not edit. If you edit boxes/braces on an element, append `view REF --cells --out {prep_dir}/p{page}_recheck.png`, Read it, then run `pin REF --reviewed \"...\"`.")
    elif imgs.get("head_png"):
        wf.append(f"- `p{page}_head.png` shows the printed header crop for `structure --apply`; no whole-page `pin --reviewed` is needed unless remaining checks ask for it.")
    pkt += wf
    pkt_path = prep_dir / f"p{page}.md"
    pkt_path.write_text("\n".join(pkt) + "\n", encoding="utf-8")
    return {**base_stats, "page": page, "problems": len(problems), "failing_sums": failing_sums,
            "diga_suite": all_suite, "boxes_reliable": all_reliable, "packet": str(pkt_path),
            "images": imgs, "errors": prep_errors, "sec": round(time.time() - t0 + base_stats.get("sec", 0.0), 1)}


def _local_prep_workers(pcfg: dict) -> int:
    """Concurrency for local custom-model pre-reads: parallel when llama-server is live, else 1."""
    raw = (os.environ.get("DIGA_LOCAL_PREP_WORKERS") or "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    if os.environ.get("DIGA_VLM_BACKEND", "").strip().lower() == "pytorch":
        return 1
    try:
        from .models import diga_bridge

        if diga_bridge._vlm_server_live():
            return min(4, max(2, int(pcfg.get("max_workers") or 4)))
    except Exception:          # noqa: BLE001
        pass
    return 1


def run_unit_prep(run: dict, cfg: dict | None = None, say=lambda *a: None) -> dict:
    """Run parallel mechanical preparation on a unit's pages before its agent(s) start."""
    t0 = time.time()
    pcfg = config(cfg)
    if not pcfg["enabled"]:
        return {"enabled": False}
    slug, uid = run["slug"], run["unit"]
    h = H.load(slug)
    if run.get("trial"):
        from . import runner
        unit = runner.trial_unit(run)
    else:
        unit = next((u for u in h.get("unit", []) if u["id"] == uid), None)
    if not unit or not unit.get("pages"):
        return {"enabled": True, "pages": [], "sec": 0.0}

    pages = sorted(set(unit["pages"]))
    by = prep_by(run)
    prep_dir = Path(run["dir"]) / "prep"
    prep_dir.mkdir(parents=True, exist_ok=True)
    dpi = book_ocr_dpi(slug)
    max_w = max(1, min(pcfg["max_workers"], len(pages)))
    reads_done: list[dict] = []
    stages: dict[str, float] = {}

    aux = _book_aux_habits(slug, set(pages)) if pcfg["pre_read"] else {"build": False, "text_blocks": False, "head": False, "footnotes": False}
    head_hint = lib.source_dir(slug) / "hints" / "head.txt"
    fn_hint = lib.source_dir(slug) / "hints" / "footnotes.txt"

    # Stage 1: overlap GPU OCR (paddle, skipped only when custom neural reader handles every unit table
    # and another OCR engine remains), CPU OCR (rapid), and table + head pre-reads from t=0; launch
    # footnotes and page-build blocks as soon as word boxes are ready.
    t_s = time.time()
    default_tbl_reader = readers.default_reader("table")
    custom_default = readers.is_custom(default_tbl_reader)
    aux_reader = (
        "diga-vlm:4bit" if default_tbl_reader == "diga-suite:4bit"
        else "diga-vlm" if default_tbl_reader == "diga-suite"
        else None
    )

    el_main = unit.get("element")
    need_tbl = bool(unit.get("tables", True) and el_main)
    want_blocks = bool(pcfg["pre_read"] and (aux["text_blocks"] or aux["build"]))
    blk_name = "text" if aux["text_blocks"] else "build"
    table_jobs: list[tuple] = []
    prep_h = h.get("prep") or {}
    explicit_times = prep_h.get("readings") if prep_h.get("readings") is not None else prep_h.get("times")
    if explicit_times is not None:
        times = max(1, min(2, int(explicit_times)))
    elif custom_default:
        times = 1
    else:
        times = max(1, min(2, int((h.get("method") or {}).get("readings") or 1)))

    page_layouts: dict[int, dict] = {}
    multi_table_pages: set[int] = set()
    if pcfg["pre_read"] and unit.get("tables", True) and _unitprep_layout_enabled():
        t_lay = time.time()
        page_layouts, multi_jobs = _discover_page_layouts(slug, pages, unit, h, times, say=say)
        for job in multi_jobs:
            table_jobs.append(job)
            multi_table_pages.add(job[0])
        if page_layouts:
            stages["1a_layout"] = round(time.time() - t_lay, 1)

    if pcfg["pre_read"] and need_tbl:
        for p in pages:
            if p in multi_table_pages:
                continue
            if element.Element(lib.Ref(slug, p, el_main)).exists():
                continue
            hint = select_table_hint(slug, p, unit, h)
            if hint is not None:
                table_jobs.append((p, el_main, "table", hint, times, None))

    engines = words.book_engines(slug) or list(words.ENGINES)
    if custom_default and "paddle" in engines and len([e for e in engines if e != "paddle"]) >= 1:
        job_pages = {p for p, *_ in table_jobs}
        saw_tbl = bool(job_pages)
        all_tables_custom = True
        for p in pages:
            existing_tbls = [
                e for e in element.all_elements(slug, pages={p})
                if not e.state().get("retired")
                and e.state().get("kind") == "table"
                and not pin.text_like(e, e.state())
                and e.ref.element not in ("head", "footnotes", "contents")
            ]
            if existing_tbls:
                saw_tbl = True
                for e in existing_tbls:
                    ev = pin.reading_evidence(e)
                    if not (ev["has_cell_boxes"] and ev["boxes_reliable"]):
                        all_tables_custom = False
                        break
            if need_tbl and not element.Element(lib.Ref(slug, p, el_main)).exists() and p not in job_pages:
                all_tables_custom = False
            if not all_tables_custom:
                break
        if saw_tbl and all_tables_custom:
            engines = [e for e in engines if e != "paddle"]

    todo_by_en: dict[str, list[int]] = {}
    for en in engines:
        have = {p for p in pages if (words.load_words(slug, p) or {"engines": {}})["engines"].get(en)}
        todo = [p for p in pages if p not in have]
        if todo and not words.engine_missing(en, slug):
            todo_by_en[en] = todo

    table_pages = {p for p, *_ in table_jobs} | {p for p in pages if el_main and element.Element(lib.Ref(slug, p, el_main)).exists()}
    has_tables = bool(unit.get("tables", True))
    blk_1b_pages = [p for p in pages if want_blocks and not element.Element(lib.Ref(slug, p, blk_name)).exists() and (not has_tables or p in table_pages)]

    local_w = _local_prep_workers(pcfg) if custom_default else 1
    tbl_local_w = max(1, local_w - 1) if local_w > 1 else 1
    t_ocr = time.time()
    ocr_engines_done: dict[str, int] = {}
    max_bg = max(4, len(table_jobs) + len(pages) * 3 + 2)
    with (
        cf.ThreadPoolExecutor(max_workers=max_bg) as ex,
        cf.ThreadPoolExecutor(max_workers=tbl_local_w) as local_tbl_ex,
        cf.ThreadPoolExecutor(max_workers=local_w) as local_aux_ex,
    ):
        tbl_ex = local_tbl_ex if custom_default else ex
        aux_ex = (local_aux_ex if local_w > 1 else local_tbl_ex) if custom_default else ex
        rapid_fut = (ex.submit(words.run_rapid_words, slug, todo_by_en["rapid"], dpi, min(3, len(todo_by_en["rapid"])))
                     if "rapid" in todo_by_en else None)
        head_futs: dict[int, cf.Future] = {}
        tbl_futs: list[cf.Future] = []

        def _submit_head_and_tables() -> None:
            for p, nm, kind, hint, t_cnt, box in table_jobs:
                tbl_futs.append(tbl_ex.submit(_pre_read_one, run, slug, p, nm, kind, hint, t_cnt, False, False, box, by))
            if pcfg["pre_read"] and aux["head"] and head_hint.is_file():
                for p in pages:
                    head_futs[p] = aux_ex.submit(_pre_read_one, run, slug, p, "head", "table", head_hint, 1, False, False, [0, 0, 1000, 220], by, reader=aux_reader)

        if custom_default and "paddle" in todo_by_en:
            ocr_engines_done["paddle"] = len(words.run_paddle_words(slug, todo_by_en["paddle"], dpi))
            _submit_head_and_tables()
        else:
            _submit_head_and_tables()
            if "paddle" in todo_by_en:
                ocr_engines_done["paddle"] = len(words.run_paddle_words(slug, todo_by_en["paddle"], dpi))
            elif rapid_fut is not None:
                ocr_engines_done["rapid"] = len(rapid_fut.result())
                rapid_fut = None
        if rapid_fut is not None and custom_default and "paddle" in todo_by_en:
            ocr_engines_done["rapid"] = len(rapid_fut.result())
            rapid_fut = None

        stages["1a_ocr"] = round(time.time() - t_s, 1)
        t_s = time.time()

        fn_jobs: list[tuple] = []
        if pcfg["pre_read"] and aux["footnotes"] and fn_hint.is_file():
            for p in pages:
                if element.Element(lib.Ref(slug, p, "footnotes")).exists():
                    continue
                fbox = _footnotes_box(slug, p)
                if fbox is not None:
                    fn_jobs.append((p, "footnotes", "table", fn_hint, 1, fbox))

        def _read_build_after_aux(p: int, has_fn: bool) -> dict:
            if p in head_futs:
                head_futs[p].result()
            p_tbls = [nm for pg, nm, *_ in table_jobs if pg == p]
            base_parts = p_tbls if p_tbls else ([el_main] if el_main else [])
            ep_list = [*base_parts, *(["footnotes"] if has_fn else [])]
            env_ep = {"DIGA_EXPECTED_PARTS": ",".join(ep_list)} if ep_list else None
            return _pre_read_one(run, slug, p, blk_name, "text", None, 1, True, True, None, by, extra_env=env_ep)

        n_jobs = len(table_jobs) + len(fn_jobs) + len(blk_1b_pages)
        if n_jobs:
            mode_s = (
                f"in parallel ({local_w} local GPU workers)"
                if (custom_default and local_w > 1)
                else "sequentially on local GPU"
                if custom_default
                else "in parallel"
            )
            say(f"  unit prep: pre-reading {n_jobs} page element(s) {mode_s}")
        fn_futs = {p: aux_ex.submit(_pre_read_one, run, slug, p, nm, kind, hint, t_cnt, False, False, box, by, reader=aux_reader)
                   for p, nm, kind, hint, t_cnt, box in fn_jobs}
        blk_1b_futs = [ex.submit(_read_build_after_aux, p, p in fn_futs) for p in blk_1b_pages]
        if rapid_fut is not None:
            ocr_engines_done["rapid"] = len(rapid_fut.result())
        for f in [*tbl_futs, *fn_futs.values(), *blk_1b_futs, *head_futs.values()]:
            reads_done.append(f.result())

    if ocr_engines_done:
        for p in pages:
            words.refit_page(slug, p)
        ocr_sec = round(time.time() - t_ocr, 1)
        say(f"  unit prep: ocr {len(pages)} pages at {dpi} dpi -> {ocr_engines_done} ({ocr_sec}s overlapped)")
        ocr_res = {"ran": len(pages), "engines": ocr_engines_done, "sec": ocr_sec}
    else:
        ocr_res = {"ran": 0, "sec": 0.0}

    # Stage 1c + 2a: overlap page-build block pre-reads with pinning/naming/parting of existing tables
    stages["1b_paddle_tables"] = round(time.time() - t_s, 1)
    t_s = time.time()
    mp = lib.read_map(slug)
    blk_futs = []
    if pcfg["pre_read"] and (aux["text_blocks"] or aux["build"]):
        blk_name = "text" if aux["text_blocks"] else "build"
        el_main = unit.get("element")
        need_tbl = bool(unit.get("tables", True) and el_main)
        blk_pages = [
            p for p in pages
            if p not in blk_1b_pages
            and not element.Element(lib.Ref(slug, p, blk_name)).exists()
            and (not has_tables or (el_main and element.Element(lib.Ref(slug, p, el_main)).exists()) or p in multi_table_pages)
        ]
    else:
        blk_pages = []
    if blk_pages:
        env_ep = {"DIGA_EXPECTED_PARTS": el_main} if el_main else None
        with cf.ThreadPoolExecutor(max_workers=max_w) as ex:
            blk_futs = [ex.submit(_pre_read_one, run, slug, p, blk_name, "text", None, 1, True, True, None, by, extra_env=env_ep) for p in blk_pages]
            meta_stats = _pin_and_meta_pages(slug, pages, mp, by)
            for f in blk_futs:
                reads_done.append(f.result())
        re_blk = _pin_and_meta_pages(slug, pages, mp, by)
        for p in pages:
            meta_stats[p]["pinned"] += re_blk[p]["pinned"]
            meta_stats[p]["named"] += re_blk[p]["named"]
            meta_stats[p]["parted"] += re_blk[p]["parted"]
    else:
        meta_stats = _pin_and_meta_pages(slug, pages, mp, by)
    stages["2a_pin_blocks"] = round(time.time() - t_s, 1)

    # Stage 2b: parallel check + zero-edit bulk_settle, zero-edit reconcile stands, then shared first-look
    t_s = time.time()
    all_tables = []
    skipped_tables = []
    with cf.ThreadPoolExecutor(max_workers=max_w) as ex:
        cs_futs = {p: ex.submit(_check_and_settle_page, slug, p, by, run) for p in pages}
        cs_stats = {}
        for p in pages:
            st_c, tbls, skipped = cs_futs[p].result()
            cs_stats[p] = st_c
            all_tables.extend(tbls)
            skipped_tables.extend(skipped)
    if skipped_tables:
        for p, n_st in _apply_zero_edit_stands(skipped_tables, by).items():
            cs_stats[p]["settled"] += n_st
    stages["2b_check_settle"] = round(time.time() - t_s, 1)
    t_s = time.time()
    fl_failed = False
    if pcfg.get("pre_first_look", True) and all_tables:
        t_fl = time.time()
        try:
            fl_res = firstlook.run_many(all_tables, by)
            dt_fl = round((time.time() - t_fl) / max(1, len(pages)), 1)
            for el in all_tables:
                r = fl_res.get(str(el.ref)) or {}
                if r.get("places"):
                    cs_stats[el.ref.page]["first_looked"] += 1
                    cs_stats[el.ref.page]["sec"] = round(cs_stats[el.ref.page]["sec"] + dt_fl, 1)
        except Exception:          # noqa: BLE001
            fl_failed = True
    stages["2b_first_look"] = round(time.time() - t_s, 1)

    # Stage 2c: re-pin only pages whose tables moved during settle/first-look (or all table pages if first-look aborted)
    t_s = time.time()
    fl_pages = {el.ref.page for el in all_tables} if fl_failed else set()
    dirty_pages = [p for p in pages if cs_stats[p]["settled"] > 0 or cs_stats[p]["first_looked"] > 0 or p in fl_pages]
    if dirty_pages:
        re_meta = _pin_and_meta_pages(slug, dirty_pages, mp, by)
        for p in dirty_pages:
            meta_stats[p]["pinned"] += re_meta[p]["pinned"]
    stages["2c_repin"] = round(time.time() - t_s, 1)

    # Stage 2d: local page-build blocks pre-read on diga-suite pages with extra parts or unheld body lines
    t_s = time.time()
    local_blk_pages: list[int] = []
    if pcfg.get("pre_read", True) and pcfg.get("pre_blocks", True):
        for p in pages:
            p_els = [e for e in element.all_elements(slug, pages={p}) if not e.state().get("retired")]
            if _should_pre_read_local_blocks(slug, p, p_els, pcfg, layout_summary=page_layouts.get(p)):
                local_blk_pages.append(p)
    if local_blk_pages:
        txt_reader = readers.default_reader("text")
        say(f"  unit prep: pre-reading local text --blocks on {len(local_blk_pages)} page(s)")
        lb_w = min(_local_prep_workers(pcfg), len(local_blk_pages))
        with cf.ThreadPoolExecutor(max_workers=max(1, lb_w)) as ex:
            lb_futs = [
                ex.submit(_pre_read_one, run, slug, p, "text", "text", None, 1, True, True, None, by, reader=txt_reader)
                for p in local_blk_pages
            ]
            for f in lb_futs:
                reads_done.append(f.result())
        re_lb = _pin_and_meta_pages(slug, local_blk_pages, mp, by)
        for p in local_blk_pages:
            meta_stats[p]["pinned"] += re_lb[p]["pinned"]
            meta_stats[p]["named"] += re_lb[p]["named"]
            meta_stats[p]["parted"] += re_lb[p]["parted"]
    stages["2d_local_blocks"] = round(time.time() - t_s, 1)

    # Stage 3: parallel per-page verify, overlay/crop rendering, and work packets
    t_s = time.time()
    page_stats = []
    with cf.ThreadPoolExecutor(max_workers=max_w) as ex:
        futs = {p: ex.submit(_packet_for_page, slug, p, unit, h, run, prep_dir, pcfg, {**meta_stats[p], **cs_stats[p]}, mp) for p in pages}
        for p in pages:
            page_stats.append(futs[p].result())
    stages["3_packets"] = round(time.time() - t_s, 1)

    total_sec = round(time.time() - t0, 1)
    summary = {
        "enabled": True,
        "sec": total_sec,
        "stages": stages,
        "ocr": ocr_res,
        "reads": [r for r in reads_done if not r.get("skipped")],
        "pages": page_stats,
        "remaining_problems": sum(x["problems"] for x in page_stats),
    }
    if page_layouts:
        summary["layout"] = {str(p): info for p, info in sorted(page_layouts.items())}
    (prep_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    say(f"  unit prep done in {total_sec}s: {len(pages)} pages prepared, {summary['remaining_problems']} page-level checks left")
    return summary
