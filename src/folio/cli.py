"""folio: documents that agents can find their way through, read on demand,
doubt, and repair at the source."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import sys
from pathlib import Path

from . import checks, lib, pdf, readers
from .element import Element, all_elements, differences, from_csv, label_of, to_csv
from .lib import FolioError, Ref

OUT: dict = {}


def say(*lines):
    for l in lines:
        print(l)


# ---- sources ---------------------------------------------------------------

def cmd_add(a):
    by, path = lib.who(a.by), Path(a.file).expanduser().resolve()
    sha = lib.sha256_file(path)
    root = lib.home()
    for d in (root / "sources").glob("*/source.json"):
        if lib.read_json(d)["sha256"] == sha:
            raise FolioError(f"this file is already registered as '{d.parent.name}'")
    slug = lib.slugify(a.slug or path.stem).replace("_", "-")
    sdir = root / "sources" / slug
    if sdir.exists():
        raise FolioError(f"'{slug}' is taken by another file; choose another --slug")
    dest = root / "blobs" / f"{sha}.pdf"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        (os.symlink if a.link else shutil.copy2)(path, dest)
    d = pdf.describe(dest)
    lib.write_json(sdir / "source.json", {
        "slug": slug, "sha256": sha, "bytes": path.stat().st_size, "original_filename": path.name,
        "obtained_from": a.source, "added": lib.now(), "by": by, "pdf_pages": d["pdf_pages"],
        "text_layer": d["text_layer"], "facts": {}})
    for b in d["bookmarks"]:
        lib.append_jsonl(sdir / "map.jsonl", lambda ex, b=b: {
            "id": f"m{len(ex) + 1:03d}", "kind": "section", "label": None, "title": b["title"], "printed_page": None,
            "pdf_pages": [b["pdf_page"]], "basis": "the PDF's own bookmarks", "by": by, "at": lib.now()})
    (sdir / "notes.md").write_text(f"# What readers have learned about {slug}\n\n")
    say(f"added {slug}: {d['pdf_pages']} pages, " + ("with a text layer" if d["text_layer"] else "no text layer (pages must be read to be searched)"),
        f"  sha256 {sha}", f"  {len(d['bookmarks'])} bookmarks taken into the map",
        "next: folio fact (what it is, on what basis) · folio find · folio text <slug>/p<N>")


def cmd_sources(a):
    for d in sorted((lib.home() / "sources").glob("*/source.json")):
        s = lib.read_json(d)
        els = all_elements(s["slug"])
        open_n = sum(len(e.open_issues()) for e in els)
        title = (s["facts"].get("title") or {}).get("value") or f"(untitled; file was {s['original_filename']})"
        say(f"{s['slug']}  {s['pdf_pages']}p  {len(els)} elements read  {open_n} open issues  — {title}")


def cmd_status(a):
    s = lib.source(a.source)
    say(f"{s['slug']}  sha256 {s['sha256'][:16]}…  {s['pdf_pages']} pdf pages  text layer: {'yes' if s['text_layer'] else 'no'}",
        f"  obtained from: {s['obtained_from']}")
    for k, f in s["facts"].items():
        say(f"  {k}: {f['value']}   [basis: {f['basis']}]")
    m = lib.read_jsonl(lib.source_dir(s["slug"]) / "map.jsonl")
    say(f"  map: {len(m)} entries (folio map {s['slug']})")
    els = all_elements(s["slug"])
    say(f"  read so far: {len(els)} elements on {len({e.ref.page for e in els})} of {s['pdf_pages']} pages")
    for e in els:
        st = e.state()
        rd = e.reading(st["base"])
        n_open = sum(i["open"] for i in st["issues"].values())
        say(f"    {e.ref}  v{st['version']}  {st['kind']} {len(st['rows'])}x{len(st['columns'])}  "
            f"read by {rd['method']['reader']}{'/' + rd['method']['model'] if rd['method'].get('model') else ''}  "
            f"{len(st['corrected'])} corrected  {n_open} open issues")


def cmd_fact(a):
    by, sdir = lib.who(a.by), lib.source_dir(a.source)
    s = lib.read_json(sdir / "source.json")
    s["facts"][a.field] = {"value": a.value, "basis": a.basis, "by": by, "at": lib.now()}
    lib.write_json(sdir / "source.json", s)
    say(f"{s['slug']}: {a.field} = {a.value}   [basis: {a.basis}]")


# ---- finding one's way -------------------------------------------------------

def printed_label(slug: str, page: int) -> str | None:
    for an in reversed(lib.read_jsonl(lib.source_dir(slug) / "anchors.jsonl")):
        if an["pdf_page"] == page:
            return an["printed"]
    return None


def cmd_anchor(a):
    by = lib.who(a.by)
    s = lib.source(a.source)
    lib.append_jsonl(lib.source_dir(a.source) / "anchors.jsonl", lambda ex: {
        "pdf_page": a.pdf_page, "printed": a.printed, "seen": a.seen, "by": by, "at": lib.now()})
    say(f"{s['slug']}: pdf page {a.pdf_page} is printed page {a.printed}   [seen: {a.seen}]")


def cmd_map(a):
    s = lib.source(a.source)
    entries = lib.read_jsonl(lib.source_dir(a.source) / "map.jsonl")
    read = {(e.ref.page, e.ref.element) for e in all_elements(s["slug"])}
    for m in entries:
        line = f"{m['kind']} {m.get('label') or ''} — {m['title']}"
        if a.grep and not re.search(a.grep, line, re.I):
            continue
        pages = m.get("pdf_pages") or []
        got = sorted(f"{s['slug']}/p{p}/{el}" for p, el in read if p in pages)
        where = f"pdf {','.join(map(str, pages))}" if pages else "pdf page not yet found"
        say(f"{m['id']}  {line}   printed p.{m.get('printed_page') or '?'}, {where}"
            + (f"   read: {' '.join(got)}" if got else "   not read") + f"   [basis: {m['basis']}]")
    if not entries:
        say("the map is empty: find the contents pages (folio find, folio text) and record what they list with folio map-add")


def cmd_map_add(a):
    by = lib.who(a.by)
    rec = lib.append_jsonl(lib.source_dir(a.source) / "map.jsonl", lambda ex: {
        "id": f"m{len(ex) + 1:03d}", "kind": a.kind, "label": a.label, "title": a.title, "printed_page": a.printed,
        "pdf_pages": a.pdf_pages or [], "basis": a.basis, "by": by, "at": lib.now()})
    say(f"mapped {rec['id']}: {a.kind} {a.label or ''} — {a.title}")


def cmd_notes(a):
    path = lib.source_dir(a.source) / "notes.md"
    if a.add:
        by = lib.who(a.by)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"- {a.add}  _({by}, {lib.now()[:10]})_\n")
    say(path.read_text().rstrip())


def cmd_find(a):
    s = lib.source(a.source)
    slug = s["slug"]
    rx = re.compile(a.pattern, re.I)
    lo, hi = (a.pages + [a.pages[0]])[:2] if a.pages else (1, s["pdf_pages"])
    hits, n = [], 0
    read_pages = set()
    for e in all_elements(slug):
        if not lo <= e.ref.page <= hi:
            continue
        st = e.state()
        if st["kind"] == "text":
            read_pages.add(e.ref.page)
        for rid, cells in st["rows"].items():
            line = " | ".join(v for v in cells.values() if v)
            if rx.search(line):
                hits.append((e.ref.page, f"{e.ref}/{rid}", f"read v{st['version']}", line))
    if s["text_layer"]:
        for p, lines in pdf.survey(slug).items():
            if lo <= int(p) <= hi and int(p) not in read_pages:
                hits += [(int(p), f"{slug}/p{p}", "text layer", l) for l in lines if rx.search(l)]
    for page, ref, quality, line in sorted(hits)[:a.max]:
        say(f"{ref}   [{quality}]   {line[:160]}")
        n += 1
    if len(hits) > n:
        say(f"… {len(hits) - n} more (narrow with --pages A B, or raise --max)")
    if not s["text_layer"]:
        say(f"note: this file has no text layer, so only the {len(read_pages)} pages read so far were searched")
    elif not hits:
        say("nothing found. The text layer is rough OCR: try a shorter or looser pattern, or read the contents pages")


def _box(a):
    return [float(v) for v in a.box] if getattr(a, "box", None) else None


def cmd_text(a):
    ref = Ref.parse(a.ref).need("page")
    el = Element(Ref(ref.slug, ref.page, "text"))
    if not el.exists():
        s = lib.source(ref.slug)
        reader = a.reader or ("textlayer" if s["text_layer"] else "vlm")
        cols, rows, method, notes = readers.read(reader, ref.slug, ref.page, "text", _box(a), a.hint)
        el.add_reading("text", cols, rows, method, lib.who(a.by or f"folio text ({reader})"), box=_box(a), notes=notes)
    elif a.reader:
        return _reread(el, a.reader, a.hint, lib.who(a.by), a.adopt)
    _show(el, None, False)


def cmd_read(a):
    ref = Ref.parse(a.ref).need("page")
    by = lib.who(a.by)
    el = Element(Ref(ref.slug, ref.page, a.name))
    if el.exists():
        raise FolioError(f"{el.ref} has been read already; folio reread {el.ref} adds another reading to compare")
    cols, rows, method, notes = readers.read(a.reader, ref.slug, ref.page, a.kind, _box(a), a.hint)
    el.add_reading(a.kind, cols, rows, method, by, box=_box(a), notes=notes)
    say(f"{el.ref}: read by {method['reader']} ({method.get('model')}), {len(rows)} rows x {len(cols)} columns")
    if notes:
        say(f"  the reader notes: {notes}")
    say(f"next: folio show {el.ref} · folio check {el.ref}")


def _compare(el: Element, rd: dict, by: str) -> None:
    st = el.state()
    d = differences(st, rd)
    cells = max(1, d["rows_matched"] * d["cols_matched"])
    say(f"  compared with the current content (v{st['version']}): rows {d['rows_matched']}/{d['rows_current']} matched "
        f"(other has {d['rows_other']}), columns {d['cols_matched']}/{d['cols_current']}, {len(d['diffs'])} cells differ")
    if st["kind"] == "text":
        say(f"  text readings differ line by line as a matter of course; adopt the better one: folio adopt {el.ref} {rd['id']} --reason …")
        return
    if d["rows_matched"] < d["rows_current"] / 2 or len(d["diffs"]) > 0.4 * cells:
        iss = el.issue(None, None, f"reading {rd['id']} lays the table out differently ({d['rows_other']} rows x {d['cols_other']} columns, "
                       f"{len(d['diffs'])} of {cells} comparable cells differ): one of the two has the structure wrong",
                       by, found_by=f"disagreement:{rd['id']}")
        say("  too different to compare cell by cell: " + ("raised " + iss["id"] if iss else "already raised"))
        return
    raised = 0
    if d["only_other"] or d["only_current"]:
        iss = el.issue(None, None, f"reading {rd['id']} does not have the same rows. Only in it: {'; '.join(d['only_other']) or 'none'}. "
                       f"Only in the current content: {'; '.join(d['only_current']) or 'none'}. A row was missed, invented or split by one of them",
                       by, found_by=f"disagreement:{rd['id']}", detail={"only_other": d["only_other"], "only_current": d["only_current"]})
        raised += bool(iss)
        say(f"  rows differ — only in {rd['id']}: {d['only_other'] or 'none'}; only in the current content: {d['only_current'] or 'none'}")
    for x in d["diffs"]:
        iss = el.issue(x["row"], x["col"], f"reading {rd['id']} ({rd['method']['reader']}) has '{x['other']}' here", by,
                       found_by=f"disagreement:{rd['id']}", detail={"other": x["other"], "reading": rd["id"]})
        raised += bool(iss)
    say(f"  {raised} issues raised. Two readings disagreeing settles nothing: look at the page (folio view), then folio fix or folio confirm")


def _reread(el: Element, reader: str, hint, by: str, adopt_reason=None, box=None):
    st = el.must_exist().state()
    box = box or el.reading(st["base"]).get("box")
    cols, rows, method, notes = readers.read(reader, el.ref.slug, el.ref.page, st["kind"], box, hint)
    rd = el.add_reading(st["kind"], cols, rows, method, by, box=box, notes=notes)
    say(f"{el.ref}: new reading {rd['id']} by {method['reader']} ({method.get('model')}), {len(rows)} rows x {len(cols)} columns")
    if notes:
        say(f"  the reader notes: {notes}")
    if adopt_reason:
        el.adopt(rd["id"], adopt_reason, by)
        say(f"  adopted as the base: now v{el.version()}")
    else:
        _compare(el, rd, by)


def cmd_reread(a):
    _reread(Element(Ref.parse(a.ref)), a.reader, a.hint, lib.who(a.by), a.adopt, _box(a))


def cmd_import(a):
    by, el = lib.who(a.by), Element(Ref.parse(a.ref))
    cols, rows = from_csv(Path(a.csv))
    first = not el.exists()
    rd = el.add_reading(a.kind, cols, rows, {"reader": "import", "model": None, "how": a.method, "file": Path(a.csv).name,
                                             "file_sha256": lib.sha256_file(Path(a.csv))}, by)
    say(f"{el.ref}: kept reading {rd['id']} from {a.csv}, {len(rows)} rows x {len(cols)} columns")
    if not first:
        _compare(el, rd, by)


def cmd_compare(a):
    el = Element(Ref.parse(a.ref)).must_exist()
    rd = el.reading(a.reading)
    say(f"{el.ref}: reading {rd['id']} by {rd['method']['reader']} ({rd['method'].get('model')})")
    _compare(el, rd, lib.who(a.by))


def cmd_adopt(a):
    el = Element(Ref.parse(a.ref)).must_exist()
    el.adopt(a.reading, a.reason, lib.who(a.by))
    say(f"{el.ref}: reading {a.reading} is now the base (v{el.version()}); earlier corrections were carried over")


# ---- looking -----------------------------------------------------------------

def _show(el: Element, version, as_csv: bool, row: str | None = None):
    st = el.must_exist().state(version)
    if as_csv:
        sys.stdout.write(to_csv(st))
        return
    open_cells = {(i.get("row"), i.get("col")) for i in st["issues"].values() if i["open"]}
    cols = [c["id"] for c in st["columns"]]
    rd = el.reading(st["base"])
    say(f"# {el.ref}@{st['version']}  {st['kind']}  read by {rd['method']['reader']}"
        f"{'/' + rd['method']['model'] if rd['method'].get('model') else ''}  ({rd['id']})"
        f"  pdf page {el.ref.page}" + (f", printed {printed_label(el.ref.slug, el.ref.page)}" if printed_label(el.ref.slug, el.ref.page) else ""))

    def mark(r, c):
        v = st["rows"][r].get(c, "")
        return v + ("*" if (r, c) in st["corrected"] else "") + ("?" if (r, c) in open_cells or (r, None) in open_cells else "")
    body = [[r] + [mark(r, c) for c in cols] for r in st["rows"] if row in (None, r)]
    if st["kind"] == "text":
        for b in body:
            say(f"{b[0]}  {b[1]}")
    else:
        grid = [["row"] + cols] + body
        widths = [min(28, max(len(g[i]) for g in grid)) for i in range(len(cols) + 1)]
        for g in grid:
            say("  ".join(v[:28].ljust(w) if i < 2 else v[:28].rjust(w) for i, (v, w) in enumerate(zip(g, widths))).rstrip())
    n_open = sum(i["open"] for i in st["issues"].values())
    if st["corrected"] or n_open:
        say(f"# * corrected ({len(st['corrected'])})   ? open issue ({n_open}; folio issues {el.ref.slug})")
    if rd.get("notes"):
        say(f"# reader's notes: {rd['notes']}")


def cmd_show(a):
    ref = Ref.parse(a.ref)
    _show(Element(ref), ref.version, a.csv, ref.row)


def _where(el: Element, st: dict, row: str | None, col: str | None) -> dict | None:
    """Where on the page a row or cell is printed, as well as can be told."""
    if not row:
        box = el.reading(st["base"]).get("box")
        return {"box": box, "how": "the region this element was read from"} if box else None
    if row in st["boxes"]:
        b = st["boxes"][row]
        return {"box": [max(0, b[0] - 8), max(0, b[1] - 6), min(1000, b[2] + 8), min(1000, b[3] + 6)], "how": "the reading recorded this line's place"}
    if not lib.source(el.ref.slug)["text_layer"]:
        return None
    label = label_of(st["columns"], st["rows"][row])
    blob = lib.blob(el.ref.slug)
    found = pdf.locate(blob, el.ref.page, st["rows"][row].get(col, "") if col else "", label)
    if found:
        return found
    # the label and the value were not found in the text layer: place the row by any figure of it that is
    for v in st["rows"][row].values():
        if checks.number(v) is not None and len(v) >= 3:
            hit = pdf.locate(blob, el.ref.page, v)
            if hit:
                return {"box": [0, hit["box"][1], 1000, hit["box"][3]], "how": f"text layer: the band of '{v}', another figure of this row"}
    return None


def cmd_view(a):
    ref = Ref.parse(a.ref).need("page")
    where = {"box": _box(a), "how": "the box given"} if a.box else None
    if not where and ref.element:
        el = Element(ref).must_exist()
        where = _where(el, el.state(), ref.row, ref.col)
    box = where["box"] if where else None
    if box and a.pad:
        box = [max(0, box[0] - a.pad), max(0, box[1] - a.pad), min(1000, box[2] + a.pad), min(1000, box[3] + a.pad)]
    dpi = a.dpi or (300 if box else 110)
    name = f"p{ref.page:04d}@{dpi}" + ("_" + "-".join(str(int(v)) for v in box) if box else "") + ".png"
    out = pdf.render(lib.blob(ref.slug), ref.page, lib.cache_dir(ref.slug) / name, dpi, box)
    say(str(out))
    say(f"  pdf page {ref.page}" + (f", box {box} ({where['how']})" if box else ", whole page"
        + (" (could not place this on the page; pass --box x0 y0 x1 y1 in permille to zoom)" if ref.row else "")))


def cmd_trace(a):
    ref = Ref.parse(a.ref).need("page", "element", "row")
    el = Element(ref).must_exist()
    now = el.state()
    then = el.state(ref.version) if ref.version is not None else None
    if ref.row not in now["rows"]:
        raise FolioError(f"{el.ref} has no row '{ref.row}' (rows: {', '.join(list(now['rows'])[:6])}…)")
    cols = [ref.col] if ref.col else [c["id"] for c in now["columns"]]
    s = lib.source(ref.slug)
    rd = el.reading(now["base"])
    events = [e for e in el.events() if e.get("row") == ref.row and (not ref.col or e.get("col") in (ref.col, None))
              and not e.get("auto")]
    whole = [e for e in el.events() if e["event"] in ("adopt", "reading") or (e["event"] == "issue" and not e.get("row"))]
    others = {}
    for e in el.events():
        if e["event"] == "reading" and e["reading"] != now["base"]:
            o = el.reading(e["reading"])
            from .element import match_cols, match_rows
            orow = match_rows(now, o).get(ref.row)
            if orow:
                cells = next(r["cells"] for r in o["rows"] if r["id"] == orow)
                others[o["id"]] = {c: cells.get(oc) for c, oc in match_cols(now, o).items() if c in cols}
    where = _where(el, now, ref.row, ref.col)
    data = {"ref": str(ref), "value": {c: now["rows"][ref.row].get(c) for c in cols}, "version": now["version"],
            "value_then": {c: then["rows"].get(ref.row, {}).get(c) for c in cols} if then else None,
            "source": {"slug": s["slug"], "sha256": s["sha256"], "title": (s["facts"].get("title") or {}).get("value"),
                       "pdf_page": ref.page, "printed_page": printed_label(ref.slug, ref.page)},
            "base_reading": {"id": rd["id"], "method": rd["method"], "made": rd["made"], "by": rd["by"]},
            "other_readings": others, "events": events, "element_events": whole, "where": where}
    if a.json:
        print(json.dumps(data, ensure_ascii=False, indent=1))
        return
    label = label_of(now["columns"], now["rows"][ref.row])
    for c in cols:
        v = now["rows"][ref.row].get(c)
        line = f"{el.ref}/{ref.row}/{c} = '{v}'   (v{now['version']}; row '{label}')"
        if then is not None:
            old = then["rows"].get(ref.row, {}).get(c)
            line += f"   UNCHANGED since v{ref.version}" if old == v else f"   CHANGED: was '{old}' at v{ref.version}"
        say(line)
    src = data["source"]
    say(f"  source   {src['title'] or '(untitled)'} — sha256 {s['sha256'][:16]}…, pdf page {ref.page}"
        + (f", printed page {src['printed_page']}" if src["printed_page"] else ""))
    m = rd["method"]
    say(f"  read by  {m['reader']}" + (f" / {m['model']}" if m.get("model") else "") + (f" — {m['how']}" if m.get("how") else "")
        + f", {rd['made'][:10]}, reading {rd['id']}, for {rd['by']}")
    for rid, vals in others.items():
        say(f"  also     reading {rid} has " + ", ".join(f"{c}='{v}'" for c, v in vals.items()))
    for e in events:
        k = e["event"]
        if k == "correct":
            say(f"  n{e['n']} corrected {e['col']}: '{e['before']}' -> '{e['after']}' by {e['by']}, {e['at'][:10]} — {e['reason']}"
                + (f" [seen: {e['seen']}]" if e.get("seen") else "") + (f" [crop: {el.dir / e['evidence']['crop']}]" if e.get("evidence") else ""))
        elif k == "issue":
            status = "OPEN" if now["issues"][e["id"]]["open"] else f"settled: {now['issues'][e['id']].get('outcome')}"
            say(f"  n{e['n']} issue {e['id']} on {e.get('col') or 'the row'} ({e['found_by']}, {status}) by {e['by']} — {e['reason']}")
        elif k == "resolve":
            say(f"  n{e['n']} settled {e['issue']}: {e['outcome']} by {e['by']}" + (f" — {e['note']}" if e.get("note") else "")
                + (f" [seen: {e['seen']}]" if e.get("seen") else ""))
        elif k == "note":
            say(f"  n{e['n']} note on {e.get('col') or 'the row'} by {e['by']}: {e['text']}")
    for i in now["issues"].values():
        if i["open"] and i.get("row") == ref.row and ref.col and i.get("col") not in (ref.col, None):
            say(f"  nearby   open issue {i['id']} on {i['col']} in this row ({i['found_by']}): {i['reason']}")
    if not events:
        say("  history  no corrections, doubts or notes on this yet: the value is exactly what the reading produced")
    say(f"  look     folio view {ref}" + (f"   ({where['how']})" if where else "   (place on the page unknown; the whole page is shown)"))


# ---- doubting and repairing ----------------------------------------------------

def cmd_flag(a):
    ref = Ref.parse(a.ref).need("page", "element")
    el = Element(ref).must_exist()
    iss = el.issue(ref.row, ref.col, a.reason, lib.who(a.by), found_by=a.found_by)
    say(f"raised {iss['id']} on {ref}: {a.reason}" if iss else "that doubt is already open")


def cmd_check(a):
    el = Element(Ref.parse(a.ref)).must_exist()
    by = lib.who(a.by or "folio check")
    rels = checks.table_sums(el.state())
    raised = 0
    for r in rels:
        span = "+".join(r["members"]) if r["of"] == "blocks" else f"{r['members'][0]}..{r['members'][-1]}"
        op = "mean" if r["of"] == "mean" else "sum"
        say(f"{r['axis'][:-1]} {r['total']} = {op} of {span}: holds in {r['matches']}/{r['comparable']}")
        for b in r["bad"]:
            iss = el.issue(b["row"], b["col"], f"states {b['printed']}, but the {op} of {span} is {b['sum']} (off by {round(b['printed'] - b['sum'], 1)}); "
                           f"the slip may be here or in any line of the sum", by, found_by=f"check:{op}",
                           detail={"members": r["members"], "axis": r["axis"], "printed": b["printed"], "sum": b["sum"]})
            raised += bool(iss)
            say(f"    does not close at {el.ref}/{b['row']}/{b['col']}: printed {b['printed']}, {op} {b['sum']}" + ("" if iss else "  (already raised)"))
    still = {(b["row"], b["col"]) for r in rels for b in r["bad"]}
    for i in el.open_issues():
        if i["found_by"].startswith("check:") and (i.get("row"), i.get("col")) not in still:
            el.resolve(i["id"], "closes now", by, note=f"at v{el.version()} the arithmetic that raised this holds")
            say(f"settled {i['id']} on {i['row']}/{i['col']}: the relation closes now")
    if not rels:
        say("no sum relations found in this table: nothing was checked")
    say(f"{raised} issues raised. Arithmetic says where to look, not what to write: folio view the cells, then folio fix or folio confirm")


def _evidence(el: Element, st: dict, row: str, col: str, box) -> dict | None:
    where = {"box": box, "how": "the box given"} if box else _where(el, st, row, col)
    if not where:
        return None
    tmp = pdf.render(lib.blob(el.ref.slug), el.ref.page, lib.cache_dir(el.ref.slug) / "_evidence.png", 300, where["box"])
    sha = lib.sha256_file(tmp)
    dest = el.dir / "evidence" / f"{sha[:16]}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(tmp, dest)
    return {"crop": f"evidence/{dest.name}", "crop_sha256": sha, "box": where["box"], "how": where["how"], "dpi": 300}


def cmd_fix(a):
    ref = Ref.parse(a.ref).need("page", "element", "row", "col")
    el, by = Element(ref).must_exist(), lib.who(a.by)
    st = el.state()
    if ref.row not in st["rows"]:
        raise FolioError(f"{el.ref} has no row '{ref.row}'")
    ev = el.correct(ref.row, ref.col, a.to, by, a.reason, a.seen, _evidence(el, st, ref.row, ref.col, _box(a)), a.expect)
    say(f"{el.ref}/{ref.row}/{ref.col}: '{ev['before']}' -> '{a.to}'  (now v{el.version()})",
        f"  seen: {a.seen}" + (f"   crop kept: {el.dir / ev['evidence']['crop']}" if ev.get("evidence") else "   (no crop: place unknown; pass --box)"))


def cmd_confirm(a):
    ref = Ref.parse(a.ref).need("page", "element")
    el, by = Element(ref).must_exist(), lib.who(a.by)
    issues = el.open_issues(ref.row, ref.col) if ref.row else [i for i in el.open_issues() if not i.get("row")]
    if a.issue:
        issues = [i for i in el.open_issues() if i["id"] == a.issue]
    if not issues:
        raise FolioError(f"no open issue on {ref}")
    for i in issues:
        el.resolve(i["id"], a.outcome, by, note=a.note, seen=a.seen)
        say(f"settled {i['id']} on {ref}: {a.outcome} — the value stands   [seen: {a.seen}]")


def cmd_note(a):
    ref = Ref.parse(a.ref).need("page", "element", "row")
    Element(ref).must_exist().note(ref.row, ref.col, a.text, lib.who(a.by))
    say(f"noted on {ref}")


def cmd_issues(a):
    slugs = [lib.source(a.source)["slug"]] if a.source else [d.parent.name for d in sorted((lib.home() / "sources").glob("*/source.json"))]
    n = 0
    for slug in slugs:
        for el in all_elements(slug):
            for i in el.state()["issues"].values():
                if i["open"] or a.all:
                    ref = Ref(slug, el.ref.page, el.ref.element, None, i.get("row"), i.get("col"))
                    say(f"{i['id']}  {ref}  {'open' if i['open'] else i.get('outcome')}  [{i['found_by']}]  "
                        + (f"'{i['value']}': " if i.get("value") is not None else "") + i["reason"])
                    n += 1
    say(f"{n} " + ("issues" if a.all else "open issues"))


def cmd_log(a):
    el = Element(Ref.parse(a.ref)).must_exist()
    for e in el.events():
        rest = {k: v for k, v in e.items() if k not in ("n", "event", "at", "by", "evidence", "detail", "auto") and v is not None}
        say(f"n{e['n']}  {e['at'][:16]}  {e['event']:8} {json.dumps(rest, ensure_ascii=False)}  — {e['by']}")


# ---- using the content elsewhere -------------------------------------------------

def cmd_export(a):
    ref = Ref.parse(a.ref)
    el = Element(ref).must_exist()
    st = el.state(ref.version)
    pinned = f"{el.ref}@{st['version']}"
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(to_csv(st, pinned), encoding="utf-8")
    s = lib.source(ref.slug)
    lib.write_json(Path(str(out) + ".folio.json"), {
        "element": str(el.ref), "version": st["version"], "source_sha256": s["sha256"], "base_reading": st["base"],
        "pdf_page": el.ref.page, "printed_page": printed_label(ref.slug, el.ref.page), "exported": lib.now(),
        "open_issues_at_export": sorted(i["id"] for i in st["issues"].values() if i["open"]),
        "how_to_trace": "each row's _ref plus '/<column>' names a cell: folio trace <_ref>/<column>"})
    say(f"wrote {out} ({len(st['rows'])} rows) and {out}.folio.json",
        f"  every row carries _ref = {pinned}/<row>; a cell is <_ref>/<column>. Later: folio stale {out}")


def cmd_stale(a):
    worst = 0
    for f in a.files:
        side = lib.read_json(Path(str(f) + ".folio.json"))
        if side is None:
            say(f"{f}: no {f}.folio.json beside it, so its origin is unknown")
            worst = max(worst, 2)
            continue
        el = Element(Ref.parse(side["element"]))
        then, now = el.state(side["version"]), el.state()
        changed = [(r, c, then["rows"][r].get(c), now["rows"].get(r, {}).get(c)) for r in then["rows"] for c in then["rows"][r]
                   if then["rows"][r].get(c) != now["rows"].get(r, {}).get(c)]
        new_issues = [i for i in now["issues"].values() if i["open"] and i["id"] not in side["open_issues_at_export"]]
        if not changed and not new_issues:
            say(f"{f}: current ({side['element']} is still at v{side['version']}, no new doubts)")
            continue
        worst = max(worst, 1)
        say(f"{f}: exported at v{side['version']}, {side['element']} is now v{now['version']}: {len(changed)} cells changed, {len(new_issues)} new open issues")
        for r, c, old, new in changed:
            say(f"  {side['element']}/{r}/{c}: '{old}' -> '{new}'")
        for i in new_issues:
            say(f"  doubt {i['id']} on {i.get('row') or 'the element'}/{i.get('col') or ''}: {i['reason']}")
        say(f"  refresh with: folio export {side['element']} --out {f}")
    sys.exit(worst)


def cmd_render(a):
    s = lib.source(a.source)
    slug, sdir = s["slug"], lib.source_dir(a.source)
    L = [f"# {(s['facts'].get('title') or {}).get('value') or slug}", "",
         f"`{slug}` · sha256 `{s['sha256']}` · {s['pdf_pages']} pdf pages · obtained from: {s['obtained_from']}", "",
         "_Generated by `folio render`; do not edit. The record is the event logs under `pages/`._", "", "## Facts", ""]
    L += [f"- **{k}**: {f['value']} — _basis: {f['basis']}_" for k, f in s["facts"].items()] or ["- none recorded"]
    L += ["", "## Map", "", "| | what | printed | pdf | basis |", "|---|---|---|---|---|"]
    L += [f"| {m['kind']} {m.get('label') or ''} | {m['title']} | {m.get('printed_page') or ''} | {', '.join(map(str, m.get('pdf_pages') or []))} | {m['basis']} |"
          for m in lib.read_jsonl(sdir / "map.jsonl")]
    L += ["", "## Read so far", "", "| element | version | size | read by | corrected | open issues |", "|---|---|---|---|---|---|"]
    issues = []
    for el in all_elements(slug):
        st = el.state()
        rd = el.reading(st["base"])
        op = [i for i in st["issues"].values() if i["open"]]
        issues += [(el, i) for i in op]
        L.append(f"| `{el.ref}` | {st['version']} | {len(st['rows'])}×{len(st['columns'])} {st['kind']} | "
                 f"{rd['method']['reader']} {rd['method'].get('model') or ''} | {len(st['corrected'])} | {len(op)} |")
    L += ["", "## Open issues", ""]
    L += [f"- `{Ref(slug, el.ref.page, el.ref.element, None, i.get('row'), i.get('col'))}` ({i['found_by']}): {i['reason']}" for el, i in issues] or ["- none"]
    L += ["", "## Notes", "", (sdir / "notes.md").read_text().split("\n", 1)[-1].strip() or "none"]
    (sdir / "README.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    say(f"wrote {sdir / 'README.md'}")


# ---- command line ----------------------------------------------------------------

def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="folio", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def cmd(name, fn, help, *args, by=False):
        sp = sub.add_parser(name, help=help)
        for flags, kw in args:
            sp.add_argument(*flags, **kw)
        if by:
            sp.add_argument("--by", help="who is writing (or FOLIO_BY)")
        sp.set_defaults(fn=fn)

    A = lambda *flags, **kw: (flags, kw)
    SRC, REF = A("source"), A("ref")
    BOX = A("--box", nargs=4, metavar=("X0", "Y0", "X1", "Y1"), help="a region, in permille of the page")
    READER = A("--reader", choices=["textlayer", "vlm"])
    HINT = A("--hint", help="something the reader should know about this page")

    cmd("add", cmd_add, "register a PDF", A("file"), A("--slug"), A("--from", dest="source", required=True, help="where the file came from"),
        A("--link", action="store_true", help="link to the file instead of copying it into the library"), by=True)
    cmd("sources", cmd_sources, "list sources")
    cmd("status", cmd_status, "what is known and read of a source", SRC)
    cmd("fact", cmd_fact, "record a bibliographic fact with its basis", SRC, A("field"), A("value"), A("--basis", required=True), by=True)
    cmd("anchor", cmd_anchor, "record that a pdf page carries a printed page number", SRC, A("--pdf-page", type=int, required=True),
        A("--printed", required=True), A("--seen", required=True), by=True)
    cmd("map", cmd_map, "what the book holds and where", SRC, A("--grep"))
    cmd("map-add", cmd_map_add, "add to the map", SRC, A("--kind", default="table"), A("--label"), A("--title", required=True),
        A("--printed"), A("--pdf-pages", type=int, nargs="*"), A("--basis", required=True), by=True)
    cmd("notes", cmd_notes, "what readers have learned about a book (given to later readers)", SRC, A("--add"), by=True)
    cmd("find", cmd_find, "search a source (regular expression)", SRC, A("pattern"), A("--pages", type=int, nargs="+"), A("--max", type=int, default=40))
    cmd("text", cmd_text, "the text of a page, read on first request", REF, READER, BOX, HINT, A("--adopt", metavar="REASON"), by=True)
    cmd("read", cmd_read, "read something on a page as a new element", REF, A("--as", dest="name", required=True), A("--kind", default="table", choices=["table", "text"]),
        A("--reader", choices=["textlayer", "vlm"], default="vlm"), BOX, HINT, by=True)
    cmd("reread", cmd_reread, "read an element again and compare", REF, A("--reader", choices=["textlayer", "vlm"], default="vlm"), HINT, BOX,
        A("--adopt", metavar="REASON", help="make the new reading the base at once"), by=True)
    cmd("import", cmd_import, "keep a CSV made elsewhere as a reading", REF, A("csv"), A("--method", required=True, help="how it was made"),
        A("--kind", default="table", choices=["table", "text"]), by=True)
    cmd("compare", cmd_compare, "compare a kept reading with the current content, raising a doubt where they differ", REF, A("reading"), by=True)
    cmd("adopt", cmd_adopt, "make another reading the base", REF, A("reading"), A("--reason", required=True), by=True)
    cmd("show", cmd_show, "an element's content (ref@N for an earlier version)", REF, A("--csv", action="store_true"))
    cmd("view", cmd_view, "an image of a page, element, row or cell", REF, BOX, A("--dpi", type=int), A("--pad", type=float, default=0))
    cmd("trace", cmd_trace, "where a value came from and what happened to it", REF, A("--json", action="store_true"))
    cmd("flag", cmd_flag, "raise a doubt about a cell, row or element", REF, A("--reason", required=True), A("--found-by", default="reader"), by=True)
    cmd("check", cmd_check, "let a table check its own arithmetic", REF, by=True)
    cmd("fix", cmd_fix, "correct a cell after looking at the page", REF, A("--to", required=True), A("--seen", required=True, help="what is literally printed there"),
        A("--reason", required=True), A("--expect", help="refuse unless the cell currently holds this"), BOX, by=True)
    cmd("confirm", cmd_confirm, "settle a doubt: the value stands", REF, A("--seen", required=True), A("--note"), A("--issue", help="one issue by id"),
        A("--outcome", default="as printed", choices=["as printed", "not an error", "misprint kept"]), by=True)
    cmd("note", cmd_note, "attach a remark to a cell or row", REF, A("--text", required=True), by=True)
    cmd("issues", cmd_issues, "open doubts", A("source", nargs="?"), A("--all", action="store_true"))
    cmd("log", cmd_log, "everything that happened to an element", REF)
    cmd("export", cmd_export, "write an element as CSV whose rows name where they came from", REF, A("--out", required=True))
    cmd("stale", cmd_stale, "has the source moved on since these files were exported?", A("files", nargs="+"))
    cmd("render", cmd_render, "write a readable summary page of a source", SRC)
    return p


def main(argv=None) -> int:
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    a = parser().parse_args(argv)
    try:
        a.fn(a)
    except FolioError as e:
        print(f"folio: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
