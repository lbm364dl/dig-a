"""dig-a (DIGitize Anything): from scanned pages to structured data, traced to the print. Documents that agents can
find their way through, read on demand, doubt, and repair at the source. Formerly folio (`folio` still runs this)."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import uuid
from pathlib import Path

from . import contents, names, structure, checks, explain, facts, lib, numfmt, pdf, pin, readers, reasons, slips, words
from . import settles as settles_mod
from .element import Element, all_elements, held_by_restoring, table, differences, differences_in_figures, from_csv, from_lines, from_text_lines, label_of, to_csv
from .lib import FolioError, Ref

OUT: dict = {}


def say(*lines):
    for l in lines:
        print(l, flush=True)       # flush: a long step (benchmark, recheck) must show progress when its output goes to a file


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
            "id": lib.next_map_id(ex), "kind": "section", "label": None, "title": b["title"], "printed_page": None,
            "pdf_pages": [b["pdf_page"]], "basis": "the PDF's own bookmarks", "by": by, "at": lib.now()})
    (sdir / "notes.md").write_text(f"# What readers have learned about {slug}\n\n")
    say(f"added {slug}: {d['pdf_pages']} pages, " + ("with a text layer" if d["text_layer"] else "no text layer (pages must be read to be searched)"),
        f"  sha256 {sha}", f"  {len(d['bookmarks'])} bookmarks taken into the map",
        f"next (coordinator): `dig-a harness run {slug} --note FILE` (FILE: purpose, what exists): dig-a writes the draft harness and "
        "runs the plan on Opus; do not survey or read the book yourself (skill new-book, CLAUDE.md)")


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
    m = lib.read_map(s["slug"])
    say(f"  skimmed: {len(lib.page_facts(s['slug']))} pages (kind, printed number, heading)")
    say(f"  map: {len(m)} entries (dig-a map {s['slug']})")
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

def _pins_read_otherwise(slug: str, old, new) -> dict:
    """{pdf page: cells} of the pinned parts whose cells read otherwise under the new number format: a cell that becomes a figure or
    stops being one, or states another number. Their pins were made with the old reading (the pin's fingerprint has no format)."""
    out: dict = {}
    for el in all_elements(slug):
        if not pin.sidecar_path(el).exists():
            continue
        n = sum(1 for cells in el.state()["rows"].values() for v in cells.values() if (v or "").strip()
                and (numfmt.is_figure(v.strip(), old) != numfmt.is_figure(v.strip(), new) or numfmt.value(v, old) != numfmt.value(v, new)))
        if n:
            out[el.ref.page] = out.get(el.ref.page, 0) + n
    return out


def cmd_numbers(a):
    """How a book prints its figures (R80, numfmt.py): its declaration in source.json "numbers", what given strings read as, and on a
    page, the cells read as a number and those that look like a figure but state none. --set declares the format (with --basis)."""
    slug = lib.Ref.parse(a.source).slug
    sdir = lib.source_dir(slug)
    if a.set is not None:
        if not a.basis:
            raise FolioError("--set needs --basis: what on which pages shows how the book prints its figures")
        try:
            d = json.loads(a.set)
        except ValueError as e:
            raise FolioError(f"--set takes JSON, e.g. '{{\"thousands\": [\".\"], \"parts\": [{{\"mark\": \"$\", \"radix\": 1000}}]}}': {e}")
        new = numfmt.declared({"numbers": d})        # refuses what it does not know
        old = numfmt.of(slug)
        s = lib.read_json(sdir / "source.json")
        s.pop("decimal", None)                       # the older place of the decimal mark: one place now
        if d:
            s["numbers"] = d
        else:
            s.pop("numbers", None)
        s.setdefault("facts", {})["numbers"] = {"value": d, "basis": a.basis, "by": lib.who(a.by), "at": lib.now()}
        lib.write_json(sdir / "source.json", s)
        moved = _pins_read_otherwise(slug, old, new)
        if moved:
            say(f"{slug}: pinned pages whose cells now read otherwise (a figure that was text, or another number): pdf "
                + ", ".join(f"{p} ({n} cells)" for p, n in sorted(moved.items())) + f"; pin them again: dig-a pin {slug}/pN/ELEMENT")
        elif old != new:
            say(f"{slug}: no pinned page reads otherwise")
    F = numfmt.of(slug)
    say(f"{slug}: figures are read with {F}")
    basis = (lib.source(slug).get("facts") or {}).get("numbers")
    if basis:
        say(f"  basis: {basis.get('basis')} ({basis.get('by')}, {str(basis.get('at'))[:10]})")
    for v in a.values or []:
        n = numfmt.value(v, F)
        say(f"  {v!r}: {'not a number' if n is None else n}{'' if numfmt.is_figure(v, F) else ' (not a figure)'}")
    if getattr(a, "rates", None):
        _numbers_rates(slug, F, a.rates, a.max)
    if a.page:
        nums, odd = 0, []
        for el in all_elements(slug, pages=[a.page]):
            st = el.state()
            for rid, cells in st["rows"].items():
                for cid, v in cells.items():
                    v = str(v or "").strip()
                    if not v or not re.search(r"\d", v):
                        continue
                    if numfmt.value(v, F) is not None:
                        nums += 1
                    elif numfmt.is_figure(v, F):
                        odd.append(f"{el.ref.element}/{rid}/{cid} {v!r}")
        say(f"  pdf {a.page}: {nums} cells state a number; {len(odd)} look like a figure and state none (a held digit, a range, a mark"
            " the declaration lacks)" + "".join(f"\n    {o}" for o in odd[:a.max]))


def _numbers_rates(slug: str, F, spec: str, most: int) -> None:
    """`numbers --rates CELL=BASE*RATE`: how the book cuts a figure it computed by a printed rate, measured on its clear cells (every
    table with those columns; RATE a column printing the rate on its lines, a repeat mark read as dig-a reads it, or a rate like 20%),
    before it declares "by_rate" (settles.py, docs/review.md)."""
    from collections import Counter
    from . import settles
    m = re.fullmatch(r"\s*([^=*\s]+)\s*=\s*([^=*\s]+)\s*\*\s*(.+?)\s*", spec)
    if not m:
        raise FolioError("--rates is CELL=BASE*RATE: column ids of the book's tables (importancia=valor_mercadoria*taxa), RATE a column "
                         "that prints the rate on its lines or a rate (20%)")
    c_col, b_col, r_spec = m.groups()
    fixed = settles._rate_of(r_spec)[1] if settles._RATE.fullmatch(r_spec) else None
    count, odd, tables = Counter(), [], 0
    for el in all_elements(slug):
        st = el.state()
        cols = {c["id"] for c in st.get("columns") or []}
        if st.get("kind") != "table" or c_col not in cols or b_col not in cols:
            continue
        if fixed is None and r_spec not in cols:
            continue
        rates = ({r: x[1] for r, x in settles.rate_column(el, st, r_spec).items()} if fixed is None else
                 {r: fixed for r in st["rows"]})
        tables += bool(rates)
        for r, f in rates.items():
            tc, tb = str(st["rows"][r].get(c_col) or "").strip(), str(st["rows"][r].get(b_col) or "").strip()
            if (not tc or not tb or "?" in tc + tb or numfmt.value(tc, F) is None or numfmt.value(tb, F) is None
                    or settles._doubted(el, st, r, c_col) or settles._doubted(el, st, r, b_col)):
                continue
            k = settles.cut(tc, tb, f, F)
            count[k] += 1
            if k in ("rounded", "neither") or (k == "truncated" and count["truncated"] <= 2):
                odd.append(f"{k}: p{el.ref.page}/{el.ref.element}/{r}: {tb} x {float(f) * 100:g}% printed {tc}")
    n = sum(count.values())
    say(f"  figures computed by a printed rate ({spec}, {tables} tables): {n} clear cells with a clear base; where truncating and rounding "
        f"differ, {count['truncated']} are truncated and {count['rounded']} rounded; {count['both']} where the two agree; "
        f"{count['neither']} neither (not the product either way: a misprint, another rate or base)")
    for o in ([o for o in odd if o.startswith("rounded")] + [o for o in odd if o.startswith("neither")])[:most] + \
            [o for o in odd if o.startswith("truncated")][:2]:
        say(f"    {o}")
    differ = count["truncated"] + count["rounded"]
    if differ:
        way, n_way = max((("truncated", count["truncated"]), ("rounded", count["rounded"])), key=lambda x: x[1])
        say(f"  declare it only when one way holds for (nearly) all that differ ({n_way} of {differ} are {way}), with that measurement "
            f"as the basis: dig-a numbers {slug} --set '{json.dumps({**(lib.source(slug).get('numbers') or {}), 'by_rate': way}, ensure_ascii=False)}' "
            f"--basis \"dig-a numbers --rates {spec}: {count['truncated']} truncated, {count['rounded']} rounded …\"")


def printed_label(slug: str, page: int) -> str | None:
    for an in reversed(lib.read_jsonl(lib.source_dir(slug) / "anchors.jsonl")):
        if an["pdf_page"] == page:
            return an["printed"]
    return (lib.page_facts(slug).get(page) or {}).get("printed")


def cmd_anchor(a):
    by = lib.who(a.by)
    s = lib.source(a.source)
    lib.append_jsonl(lib.source_dir(a.source) / "anchors.jsonl", lambda ex: {
        "pdf_page": a.pdf_page, "printed": a.printed, "seen": a.seen, "by": by, "at": lib.now()})
    say(f"{s['slug']}: pdf page {a.pdf_page} is printed page {a.printed}   [seen: {a.seen}]")


def cmd_map(a):
    if getattr(a, "for_", None):
        return _map_for(a)
    s = lib.source(a.source)
    entries = lib.read_map(s["slug"])
    read = {(e.ref.page, e.ref.element) for e in all_elements(s["slug"])}
    for m in entries:
        label = m.get("label") or ""
        line = f"{'' if label.lower().startswith(m['kind'].lower()) else m['kind'] + ' '}{label} — {m['title']}"
        if a.grep and not re.search(a.grep, line, re.I):
            continue
        pages = m.get("pdf_pages") or []
        got = sorted(f"{s['slug']}/p{p}/{el}" for p, el in read if p in pages)
        where = f"pdf {','.join(map(str, pages))}" if pages else "pdf page not yet found"
        say(f"{m['id']}  {line}   printed p.{m.get('printed_page') or '?'}, {where}"
            + (f"   read: {' '.join(got)}" if got else "   not read") + f"   [basis: {m['basis']}]")
    if not entries:
        say("the map is empty: find the contents pages (dig-a find, dig-a text) and record what they list with dig-a map-add")
    gone = [m for m in lib.read_map(s["slug"], everything=True) if m.get("dropped")]
    if gone:             # dropped as duplicates: out of the map, their history kept (dig-a map-set … --same-as)
        say(f"{len(gone)} item{'s' if len(gone) != 1 else ''} dropped, not shown: " + "; ".join(
            f"{m['id']}" + (f" (the same as {m['same_as']})" if m.get("same_as") else "") + f": {str(m.get('drop_reason') or '')[:60]}"
            for m in gone[:12]) + (" …" if len(gone) > 12 else ""))
    clash = lib.map_id_clashes(s["slug"])
    if clash:            # c056: entries written under an id already taken; only the last line of each id stands
        live_from = {m.get("from") for m in lib.read_map(s["slug"], everything=True) if m.get("from")}
        say(f"{len(clash)} id{'s' if len(clash) != 1 else ''} hold{'s' if len(clash) == 1 else ''} entries made from different lines, "
            "only the last of each is in the map:")
        for i, ls in sorted(clash.items()):
            hidden = {l.get("from") for l in ls} - {ls[-1].get("from")}
            elsewhere = sum(1 for f in hidden if f and f in live_from)
            say(f"  {i}: {len(hidden) + 1} different `from` ({'none, ' if None in hidden or ls[-1].get('from') is None else ''}"
                f"{', '.join(sorted(str(f) for f in hidden if f)[:3])}{' …' if len(hidden) > 4 else ''}); {len(hidden)} hidden"
                + (" (the id is dropped since)" if ls[-1].get("dropped") else "")
                + (f", {elsewhere} of them mapped again under another id" if elsewhere else "")
                + ": a hidden contents line comes back under a new id with dig-a map-from REF; an entry made otherwise with dig-a map-add")


def _map_for(a):
    """R110: where in the book print that settles a doubt may be, from the book's own structure: the map entries the row's label (and
    its table's name) point at, with their pages and what is read there. Read-only."""
    from . import waits
    s = lib.source(a.source)
    t = a.for_.strip().strip("/")
    ref = Ref.parse(f"{s['slug']}/{t}" if re.match(r"p0*\d+$", t.split("/")[0]) else t)
    if ref.page is None or not ref.element:
        raise FolioError("--for REF: a cell, row or table of the book (pN/ELEMENT[/ROW[/COL]])")
    got = waits.map_for(ref.slug, ref)
    say(f"{ref}: row label {got['label']!r}" + (f", table {got['name']!r}" if got["name"] else "")
        + f"; {len(got['entries'])} map entries on other pages point at it" + (":" if got["entries"] else
          f" (the map does not name it: look at the book's contents and sections, dig-a map {ref.slug}; then dig-a find {ref.slug} "
          "\"…\" --whole as a helper, whose silence proves nothing)"))
    for e in got["entries"]:
        rd = "; ".join(f"pdf {p}: " + ("read, its unit accepted" if p in e["accepted"] else ("read in part: " + ", ".join(els)) if els else "not read")
                       for p, els in e["read"].items())
        say(f"  {e['id']}  {e['kind']}  {str(e['title'])[:90]}   pdf {','.join(map(str, e['pages'][:8]))}   [{rd}]")
    if got["entries"]:
        say("  then: a figure of a read part settles with --settled-by same:pN/PART/ROW/COL, or is cited (--cites); a page not read is asked "
            "first (dig-a see SLUG/pN --ask \"…\" --box …), read on a region when a checked claim needs its cells (--waits-on pN/PART:what, "
            "then dig-a read SLUG/pN --as PART --box …), else the doubt is left waiting on it (--waits-on pN:what)")


def cmd_waits(a):
    """R110: open doubts that wait on print elsewhere in the book: which places, whether they are read since, which doubts come back to
    their unit. --said: doubts whose words say another place would settle them and record none. --backfill [--write]: record the place
    where the words name exactly one unread pdf page."""
    from . import harness as H, waits
    ref = Ref.parse(a.source)
    slug = ref.slug
    pages = None
    if a.unit:
        u = next((u for u in H.load(slug)["unit"] if u["id"] == a.unit), None)
        if not u:
            raise FolioError(f"{slug} has no unit {a.unit}")
        pages = set(u.get("pages") or [])
    elif ref.page is not None:
        pages = {ref.page}
    if a.backfill:
        if a.write and os.environ.get("DIGA_RUN"):
            from . import runner
            run, _ = runner.active_run()
            if run and run.get("kind") not in ("step", "project"):
                raise FolioError("waits --backfill --write records places on doubts of the whole book: a book or project step does it")
        res = waits.backfill(slug, write=a.write, by=lib.who(a.by or "dig-a waits --backfill"))
        say(f"{slug}: {res['said']} open doubts say in words that print elsewhere would settle them; {len(res['structured'])} name exactly "
            "one pdf page that is not read" + (" and now wait on it" if a.write else " (--write records it)") + f"; {len(res['left'])} "
            "are left to their unit's refresh (kind waits: the agent finds the place, the map first)")
        for x in res["structured"]:
            say(f"  {x['ref']}/{x['row']}/{x['col']} {x['issue']} -> {x['place'].split('/', 1)[1]}: '{x['words'][:80]}'")
        return
    if a.said:
        xs = waits.said(slug, pages)
        say(f"{len(xs)} open doubts say print elsewhere would settle them and record no place:")
        for x in xs:
            say(f"  {x['ref']}/{x['row']}/{x['col']} {x['issue']}: '{x['words'][:60]}'"
                + (f"; names pdf {', '.join(map(str, x['pages']))}" if x["pages"] else "") + f" :: {x['text'][:200]}")
        return
    ws = waits.waiting(slug, pages)
    n = waits.summary(slug, ws)
    if getattr(a, "json", False):
        print(json.dumps({"summary": n, "waiting": ws}, ensure_ascii=False, indent=1))
        return
    say(f"{slug}: {n['waiting']} open doubts wait on {len(n['places'])} places not read since; {n['due']} come back (the place is read since)")
    for w in sorted(ws, key=lambda w: (not w["due"], w["place"], w["ref"])):
        state = (f"COMES BACK: read {str(w['read_at'])[:16]} ({w['how']})" if w["due"] else "waiting: not read since" if w["unread"]
                 else f"read {str(w['read_at'])[:16]}, decided again since")
        say(f"  {w['ref']}/{w['row'] or ''}/{w['col'] or ''} {w['issue']} -> {w['place']}" + (f" ({w['what']})" if w.get("what") else "")
            + f"  [{state}]")


def cmd_map_add(a):
    by = lib.who(a.by)
    if getattr(a, "parent", None):          # R61: an item inside another (an entry in its section)
        from . import items as I
        rec = I.add_item(a.source, a.kind, a.title, a.pdf_pages or [], a.basis, by, parent=a.parent, label=a.label)
    else:
        rec = lib.append_jsonl(lib.source_dir(a.source) / "map.jsonl", lambda ex: {
            "id": lib.next_map_id(ex), "kind": a.kind, "label": a.label, "title": a.title, "printed_page": a.printed,
            "pdf_pages": a.pdf_pages or [], "basis": a.basis, "by": by, "at": lib.now()})
    say(f"mapped {rec['id']}: {a.kind} {a.label or ''} — {a.title}" + (f" (in {rec['parent']})" if rec.get("parent") else ""))


def cmd_map_set(a):
    """R61: change an item of the map: its parent (the section it sits in), more pdf pages, its title; or drop it as the duplicate of
    another (--same-as mMMM --reason …, or --drop "why"), keeping its history."""
    from . import items as I
    if a.same_as or a.drop is not None:
        if a.parent or a.no_parent or a.add_pages or a.title or a.pdf_pages is not None or a.kind is not None:
            raise FolioError("dropping an item changes nothing else of it: drop it alone (--same-as/--drop), change the other item apart")
        if a.drop is not None and a.reason:
            raise FolioError("the reason once: --drop \"why\", or --same-as mMMM --reason \"why\"")
        m = I.drop_item(a.source, a.item, lib.who(a.by), a.reason or a.drop or "", same_as=a.same_as)
        kids = [x["id"] for x in I.items(a.source).values() if x.get("parent_dropped") == m["id"]]
        say(f"{m['id']} dropped from the map ({m['kind']} · {m['title']})" + (f" as the same as {m['same_as']}" if m.get("same_as") else "")
            + f": {m['drop_reason']}" + (f"; {', '.join(kids)} now shown in {m['same_as']}" if kids else "")
            + (f"; elements and rows part of {m['id']} are shown as parts of {m['same_as']}" if m.get("same_as") else "")
            + "; its history stays in the map's record")
        return
    if a.reason:
        raise FolioError("--reason goes with --same-as (why the item is the same as that one)")
    m = I.update_item(a.source, a.item, lib.who(a.by), parent=a.parent, add_pages=a.add_pages, title=a.title, no_parent=a.no_parent,
                      pages=a.pdf_pages, kind=a.kind)
    say(f"{m['id']}: {m['kind']} · {m['title']}" + (f", in {m['parent']}" if m.get("parent") else "") + f", pdf {m.get('pdf_pages')}")


def cmd_part(a):
    """R61: an element is part of an item (an entry, article, table, section, or the page's furniture), in a role."""
    from . import items as I
    el = Element(Ref.parse(a.ref)).must_exist()
    if a.rows_from_roles:
        return _part_rows_from_roles(a, el)
    if a.rows:
        rows = I.parse_rows(a.rows, list(el.state()["rows"]))
        span = f"{rows[0]}–{rows[-1]}" if len(rows) > 1 else rows[0]
        if a.none:
            I.set_rows_part(el, rows, None, None, lib.who(a.by))
            say(f"{el.ref}: rows {span} ({len(rows)}) part of no item of their own now (parts of the element's item again)")
            return
        if not a.of:
            raise FolioError("--rows needs --of mNNN (the item these rows make), or --none to take them back")
        I.set_rows_part(el, rows, a.of, a.role, lib.who(a.by), continues_from=a.continues_from, continues_on=a.continues_on)
        known = I.items(el.ref.slug)
        m, own = known[a.of], I.part_of(el)
        say(f"{el.ref}: rows {span} ({len(rows)}) part of {a.of} ({m['kind']} · {m['title']}) as {a.role or 'rows'}")
        if own and own["item"] != a.of and own["item"] not in {p["id"] for p in I._parents(known, m)}:
            say(f"  note: {a.of} does not sit in {own['item']}, the item {el.ref.element} is part of: dig-a map-set {el.ref.slug} "
                f"{a.of} --parent {own['item']} if it is printed inside it")
        return
    if a.none:
        I.set_part(el, None, None, lib.who(a.by))
        say(f"{el.ref}: part of no item now")
        return
    if not a.of:
        p = I.part_of(el)
        say(f"{el.ref}: " + (f"part of {p['item']} as {p['role']}" + (f" (recorded as {p['item_dropped']}, dropped as the same item)" if p.get("item_dropped") else "")
                             + (f", from pdf {p['continues_from']}" if p.get("continues_from") else "")
                             + (f", goes on at pdf {p['continues_on']}" if p.get("continues_on") else "") if p else "part of no item"))
        rp, known = I.row_parts(el), I.items(el.ref.slug)
        for iid in dict.fromkeys(v["item"] for v in rp.values()):
            rows = [r for r, v in rp.items() if v["item"] == iid]
            say(f"  rows {rows[0]}–{rows[-1]} ({len(rows)}): part of {iid} ({(known.get(iid) or {}).get('title', '?')}) as "
                f"{rp[rows[0]]['role'] or 'rows'}")
        return
    I.set_part(el, a.of, a.role, lib.who(a.by), continues_from=a.continues_from, continues_on=a.continues_on)
    m = I.items(el.ref.slug)[a.of]
    say(f"{el.ref}: part of {a.of} ({m['kind']} · {m['title']}) as {a.role or 'a part'}")


def _part_rows_from_roles(a, el):
    """R61: one item per block of rows, each block beginning at a row recorded with the given role (a heading row: a good, a country)
    and running to the next such row; titled by that row's words; inside --parent (default: the item the element is part of)."""
    from . import items as I
    if a.rows or a.of:
        raise FolioError("--rows-from-roles makes its own items: give --kind and --parent, not --rows or --of")
    if not a.kind:
        raise FolioError("--rows-from-roles needs --kind (what each block is: e.g. the word the print uses for one entry)")
    own = I.part_of(el)
    parent = a.parent or (own or {}).get("item")
    if not parent:
        raise FolioError(f"{el.ref} is part of no item: give --parent mNNN (the item the blocks sit in), or make the element part of "
                         f"one first (dig-a part {el.ref} --of mNNN --as table)")
    known = I.items(el.ref.slug)
    if parent not in known:
        raise FolioError(f"no item {parent} in the map of {el.ref.slug}")
    st = el.state()
    if a.title_col and a.title_col not in {c["id"] for c in st["columns"]}:
        raise FolioError(f"no column {a.title_col} in {el.ref}")
    blocks = I.blocks_from_roles(el, a.rows_from_roles)
    if not blocks:
        raise FolioError(f"no row of {el.ref} has the role {a.rows_from_roles!r} (dig-a show {el.ref} --lines shows the roles)")
    held = I.row_parts(el)
    clash = sorted({held[r]["item"] for b in blocks for r in b["rows"] if r in held}, key=str)
    if clash and not a.dry_run:
        raise FolioError(f"{el.ref}: rows already part of {', '.join(clash)}: take them back first (dig-a part {el.ref} --rows … --none)")
    order = list(st["rows"])
    before = order[:order.index(blocks[0]["first"])]
    say(f"{el.ref}: {len(blocks)} block{'s' if len(blocks) != 1 else ''} from rows with role {a.rows_from_roles!r}, inside {parent} "
        f"({known[parent]['title']})" + (f"; rows {before[0]}–{before[-1]} before the first stay parts of the element's item" if before else "")
        + (" — dry run, nothing recorded" if a.dry_run else ""))
    by = None if a.dry_run else lib.who(a.by)
    for b in blocks:
        title = I.row_title(st["columns"], st["rows"][b["first"]], a.title_col) or b["first"]
        span = f"{b['rows'][0]}–{b['rows'][-1]}"
        if a.dry_run:
            say(f"  would make {a.kind} \"{title}\": rows {span} ({len(b['rows'])})" + (f"  [already part of {held[b['first']]['item']}]"
                                                                                          if b["first"] in held else ""))
            continue
        m = I.add_item(el.ref.slug, a.kind, title, [el.ref.page], a.basis or f"rows {span} of {el.ref}, from the row with role "
                       f"{a.rows_from_roles!r}", by, parent=parent)
        I.set_rows_part(el, b["rows"], m["id"], a.role or "rows", by)
        say(f"  {m['id']} {a.kind} \"{title}\": rows {span} ({len(b['rows'])})")
    if clash and a.dry_run:
        say(f"  would refuse: rows already part of {', '.join(clash)}")


def _skim(slug: str, pages: list[int], fresh: bool = False) -> dict[int, dict]:
    """Glance at pages not glanced at before, a few at a time; keep what was seen."""
    from concurrent.futures import ThreadPoolExecutor
    known = lib.page_facts(slug)
    todo = [p for p in pages if fresh or p not in known]
    path = lib.source_dir(slug) / "skims.jsonl"

    def one(p):
        try:
            rec = readers.skim(slug, p)
        except FolioError as e:
            return p, None, str(e)
        lib.append_jsonl(path, lambda ex: rec)
        return p, rec, None
    with ThreadPoolExecutor(6) as pool:
        for p, rec, err in pool.map(one, todo):
            if err:
                say(f"  p{p}: could not be skimmed ({err[:120]})")
    known = lib.page_facts(slug)
    return {p: known[p] for p in pages if p in known}


def cmd_skim(a):
    s = lib.source(a.source)
    pages = [p for p in range(a.first, (a.last or a.first) + 1, a.step) if 1 <= p <= s["pdf_pages"]]
    for p, r in _skim(s["slug"], pages, a.fresh).items():
        say(f"{s['slug']}/p{p}  {r['kind'] or '?':8} printed {r['printed'] or '—':>6}  {r['heading'] or ''}")
    say("a skim is a glance by the model: good for finding one's way, not a record of the page")


def _textlayer_number(slug: str, page: int, expect: int) -> bool:
    """Does the page print `expect` alone on a line at its top or foot? Free, and confirmed by the expectation:
    a table number there (Indisch Verslag prints '197' top left) rarely equals the page number the offset predicts."""
    s = lib.source(slug)
    if not s.get("text_layer") or s.get("rough_layer") == "ocr":
        return False
    try:
        ls = pdf.lines(lib.blob(slug), page)
    except Exception:
        return False
    def alone(l):        # nothing else printed beside it: a table number has its title on the same line, a figure its row
        return not any(o is not l and o["box"][1] < l["box"][3] and o["box"][3] > l["box"][1] for o in ls)
    return any(re.fullmatch(r"[-—–\s]*" + str(expect) + r"[-—–\s.]*", l["text"]) and (l["box"][1] < 50 or l["box"][3] > 950)
               and alone(l) for l in ls)


def find_page(slug: str, printed: str, verbose=True) -> int | None:
    """The pdf page that carries a printed page number: start from the nearest
    pages whose printed numbers are known, glance at the guess, and step by
    however far off it was. Plates and unnumbered leaves make the offset drift,
    so every step is checked against what is printed, never assumed."""
    target = lib.page_number(printed)
    if not target:
        raise FolioError(f"'{printed}' is not a page number")
    n_pages = lib.source(slug)["pdf_pages"]

    def known():
        out = {}
        for an in lib.read_jsonl(lib.source_dir(slug) / "anchors.jsonl"):
            out[an["pdf_page"]] = lib.page_number(an["printed"])
        for p, r in lib.page_facts(slug).items():
            out.setdefault(p, lib.page_number(r["printed"]))
        out = {p: v[1] for p, v in out.items() if v and v[0] == target[0]}
        if len(out) >= 3:   # a glance can misread a number: drop pairs far from how the rest of the book runs
            offs = sorted(p - n for p, n in out.items())
            mid = offs[len(offs) // 2]
            out = {p: n for p, n in out.items() if abs((p - n) - mid) <= 150}
        return out
    tried = set()
    for _ in range(14):
        k = known()
        hit = [p for p, n in k.items() if n == target[1]]
        if hit:
            return min(hit)
        if k:
            near = min(k, key=lambda p: abs(k[p] - target[1]))
            base = near + target[1] - k[near]
        else:
            base = target[1] if target[0] == "arabic" else min(target[1], 30)
        base = max(1, min(n_pages, base))
        # the page aimed at may be known already (an unnumbered leaf shifted things): try its neighbours
        guess = next((g for d in range(0, 8) for g in (base + d, base - d)
                      if 1 <= g <= n_pages and g not in tried and g not in k), None)
        if guess is None:
            break
        tried.add(guess)
        expect = target[1] + (guess - base)
        if target[0] == "arabic" and _textlayer_number(slug, guess, expect):
            lib.append_jsonl(lib.source_dir(slug) / "skims.jsonl", lambda ex: {
                "pdf_page": guess, "kind": None, "printed": str(expect), "heading": None,
                "by": "textlayer (a lone number at the top or foot, as the offset predicts)", "at": lib.now()})
            if verbose:
                say(f"  pdf {guess}: the text layer prints {expect} at the top or foot, as expected")
            continue
        got = _skim(slug, [guess]).get(guess)
        if verbose:
            say(f"  looked at pdf {guess}: printed {got['printed'] if got else '?'}" + (f" ({got['kind']})" if got else ""))
    return None


def cmd_page(a):
    s = lib.source(a.source)
    p = find_page(s["slug"], a.printed)
    if p is None:
        raise FolioError(f"could not find printed page {a.printed}; dig-a sheet / dig-a skim around where it should be")
    say(f"{s['slug']}/p{p} carries printed page {a.printed}   [basis: {lib.page_facts(s['slug'])[p]['by'] if p in lib.page_facts(s['slug']) else 'anchor'}]")


def _map_columns(el: Element, st: dict, title, page, label):
    """The title, page and label columns of a contents or register element. A column is given by id, by printed name, or by position
    (1 = first, -1 = last); several alternatives separated by `|` (`label|nr_of_table|2`) serve contents pages whose columns are named
    differently page to page, the first that exists is taken; a trailing `?` makes a column optional (none: left out, not an error)."""
    cols = [c["id"] for c in st["columns"]]
    by_name = {c["name"].strip().lower(): c["id"] for c in st["columns"]}

    def col(spec, default):
        if not spec:
            return default
        optional = spec.endswith("?")
        for one in spec.rstrip("?").split("|"):
            one = one.strip()
            if re.fullmatch(r"-?\d+", one):
                i = int(one) - 1 if int(one) > 0 else int(one)
                if -len(cols) <= i < len(cols):
                    return cols[i]
            elif one in cols:
                return one
            elif one.lower() in by_name:
                return by_name[one.lower()]
        if optional:
            return None
        raise FolioError(f"no column '{spec}' in {el.ref}: its columns are {', '.join(cols)} (or give a position, e.g. 1 or -1; "
                         f"alternatives with |, e.g. 'label|nr_of_table'; add ? to make it optional)")
    # fao-crops-1952 c001: with columns label, title, page the first column (the table number) became every entry's title. A column
    # named so wins over the position: 'title' for the entry, 'page' for the printed page, 'label' for the number
    named = lambda w: w if w in cols else by_name.get(w)
    return col(title, named("title") or cols[0]), col(page, named("page") or cols[-1]), col(label, named("label") if named("label") != named("title") else None)


def cmd_map_from(a):
    """Turn contents (or register) pages that have been read into map entries, each citing its line. Several pages in one call."""
    by, n = lib.who(a.by), 0
    for text in a.ref:
        ref = Ref.parse(text)
        el = Element(ref).must_exist()
        st = el.state()
        tcol, pcol, lcol = _map_columns(el, st, a.title, a.page, a.label)
        # a dropped item's line is not mapped again, unless --again says so (fao-crops-1952 c001: 121 entries dropped for a wrong title
        # could only come back by 121 map-adds)
        have = {m.get("from") for m in lib.read_map(ref.slug, everything=True) if not (getattr(a, "again", False) and m.get("dropped"))}
        k = 0
        for rid, cells in st["rows"].items():
            title, printed = (cells.get(tcol) or "").strip(), (cells.get(pcol) or "").strip()
            src = f"{el.ref}/{rid}"
            if not title or not lib.page_number(printed) or src in have:
                continue
            lib.append_jsonl(lib.source_dir(ref.slug) / "map.jsonl", lambda ex: {
                "id": lib.next_map_id(ex), "kind": a.kind, "label": (cells.get(lcol) or None) if lcol else None, "title": title,
                "printed_page": printed, "pdf_pages": [], "basis": f"contents line {src}", "from": src, "by": by, "at": lib.now()})
            k += 1
        n += k
        say(f"{el.ref}: {k} entries mapped (title {tcol}, page {pcol}" + (f", label {lcol}" if lcol else "") + ")")
    say(f"{n} entries mapped; their pdf pages are found when needed: dig-a map-resolve {Ref.parse(a.ref[0]).slug} --grep …")


def cmd_map_check(a):
    """Cross-check a contents or register element against the map: every line (a title and a printed page) should have a map entry
    on that printed page with a like title, made from somewhere else (the PDF's bookmarks, another contents page, the register):
    entries this element made itself prove nothing. Lists the lines no other entry confirms and the lines the map holds differently.
    A disagreement says where to look, not which of the two is right."""
    import difflib
    by_slug = {}
    for text in a.ref:
        ref = Ref.parse(text)
        el = Element(ref).must_exist()
        st = el.state()
        tcol, pcol, lcol = _map_columns(el, st, a.title, a.page, a.label)
        entries = [m for m in lib.read_map(ref.slug) if not str(m.get("from") or "").startswith(str(el.ref) + "/")]
        by_page: dict = {}
        for m in entries:
            if m.get("printed_page") not in (None, ""):
                by_page.setdefault(lib.page_number(m["printed_page"]), []).append(m)
        ok = same_page_other_title = unconfirmed = skipped = 0
        for rid, cells in st["rows"].items():
            title, printed = (cells.get(tcol) or "").strip(), (cells.get(pcol) or "").strip()
            if not title or not lib.page_number(printed):
                skipped += 1
                continue
            there = by_page.get(lib.page_number(printed), [])
            fold = _norm_label(title)
            best = max((difflib.SequenceMatcher(None, fold, _norm_label(m["title"])).ratio() for m in there), default=0)
            if best >= 0.6 or any(fold and (fold in _norm_label(m["title"]) or _norm_label(m["title"]) in fold) for m in there if len(_norm_label(m["title"])) >= 4):
                ok += 1
            elif there:
                same_page_other_title += 1
                say(f"  {el.ref}/{rid} '{title[:50]}' p.{printed}: the map has p.{printed} as " + "; ".join(f"'{m['title'][:40]}' ({m['id']})" for m in there[:3]))
            else:
                unconfirmed += 1
                say(f"  {el.ref}/{rid} '{title[:50]}' p.{printed}: no other map entry is on this printed page")
        say(f"{el.ref}: {ok} lines confirmed by other map entries, {same_page_other_title} on a page the map names differently, "
            f"{unconfirmed} on a page no other entry names, {skipped} without a title or page")


def cmd_map_resolve(a):
    s, by = lib.source(a.source), lib.who(a.by)
    for m in lib.read_map(s["slug"], everything=True):         # the version as stored: a new one is written from it
        line = f"{m['kind']} {m.get('label') or ''} — {m['title']}"
        if m.get("dropped") or m.get("pdf_pages") or not m.get("printed_page") or (a.grep and not re.search(a.grep, line, re.I)):
            continue
        p = find_page(s["slug"], m["printed_page"], verbose=False)
        if p is None:
            say(f"{m['id']}  {m['title']}: printed p.{m['printed_page']} not found")
            continue
        lib.append_jsonl(lib.source_dir(s["slug"]) / "map.jsonl", lambda ex: {
            **m, "pdf_pages": [p], "resolved": f"printed {m['printed_page']} seen on pdf {p} ({lib.page_facts(s['slug']).get(p, {}).get('by', 'anchor')})",
            "resolved_by": by, "resolved_at": lib.now()})
        say(f"{m['id']}  {m['title']}: printed p.{m['printed_page']} is {s['slug']}/p{p}")


def cmd_ocr(a):
    """Word boxes of pages (`--engine`, or the book's `word_ocr`, or paddle+rapid), kept in the cache for `dig-a pin`; and with
    `--rough` the older line OCR of a scan, for searching (`dig-a find`)."""
    s = lib.source(a.source)
    slug = s["slug"]
    pages = words.parse_pages(a.pages, s["pdf_pages"])
    engines = words.parse_engines(a.engine) if a.engine else (words.book_engines(slug) or None)
    if a.rough:
        import time
        t = time.time()
        n = pdf.ocr_run(slug, pages, a.workers, lambda i, of: print(f"  {i}/{of} pages", file=sys.stderr))
        say(f"{slug}: OCR of {n} pages in {time.time() - t:.0f}s ({len(pages) - n} were done before); "
            f"{len(pdf.ocr_have(slug))} of {s['pdf_pages']} pages now searchable with dig-a find",
            "local OCR is for finding and placing, not a record: digits and accents are often wrong")
        return
    engines = engines or list(words.ENGINES)
    dpi = a.dpi or words.DPI
    import time
    for en in engines:
        have = {p for p in pages if (words.load_words(slug, p) or {"engines": {}})["engines"].get(en)}
        todo = [p for p in pages if a.force or p not in have]
        if not todo:
            say(f"{en}: {len(pages)} pages already stored (--force to run again)")
            continue
        why = words.engine_missing(en, slug)
        if why:             # an engine that is not installed here is left out, said in one line (a machine without a GPU)
            say(f"{en}: skipped, {why}")
            continue
        t = time.time()
        say(f"{en}: {len(todo)} pages at {dpi} dpi" + (f" on the {words.paddle_device().upper()}, tiled" if en == "paddle"
                                                       else f" on the CPU (models {words.rapid_models(slug)})"))
        got = (words.run_paddle_words(slug, todo, dpi, say) if en == "paddle" else words.run_rapid_words(slug, todo, dpi, a.workers, say))
        say(f"{en}: {len(got)} of {len(todo)} pages in {time.time() - t:.0f}s")
    refit = [p for p in pages if words.refit_page(slug, p)]
    if refit:
        say(f"fitted the stored word boxes of {len(refit)} pages to the ink (stored before boxes were fitted)")
    for p in pages:
        f = words.words_path(slug, p)
        say(f"  pdf {p}: {words.summary(slug, p)}  ({f.stat().st_size // 1024} KB)" if f.exists() else f"  pdf {p}: nothing stored")
    say("word boxes are for placing and pinning, never the record: `dig-a pin REF` gives each settled cell its box"
        + ("" if words.book_engines(slug) else f"; to make them the book's rough layer set \"word_ocr\" in source.json ({','.join(engines)})"))


def cmd_layout(a):
    s = lib.source(a.source)
    slug = s["slug"]
    pages = words.parse_pages(a.pages, s["pdf_pages"])
    name = words.LAYOUT_MODELS.get(a.model.lower(), a.model)
    todo = [p for p in pages if a.force or (words.load_layout(slug, p) or {}).get("model") != name]
    if todo:
        backend, how = words.layout_backend(name)
        if backend:
            say(f"layout {name}: {len(todo)} pages, {how}")
        words.run_layout(slug, todo, a.model, say=say)        # with nothing that runs here: one line, nothing stored
    for p in pages:
        g = words.load_layout(slug, p)
        if not g:
            continue
        say(f"pdf {p} ({g['model']}):")
        for r in g["regions"]:
            say(f"  region:{r['n']:<2} {r['label']:<16} {r['score']:.2f}  {' '.join(f'{v:.0f}' for v in r['box'])}")
    say("regions are advice: `dig-a view SLUG/pN --layout` draws them, `dig-a read … --box region:N` reads from one (padded 8 permille; region:N+0 for none)")


def _live_tables(slug: str, page: int | None, element: str | None):
    from . import viewer
    out = []
    for log in viewer._logs(slug):
        el = viewer._element(slug, log)
        if (page is not None and el.ref.page != page) or (element and el.ref.element != element):
            continue
        sm = viewer.summarize(el, deep=False)
        if not sm or sm["kind"] != "table" or sm["retired"] or sm["element"] in ("head", "footnotes", "marks") or re.match(r"raw|scratch|trial|tmp", sm["element"], re.I):
            continue
        out.append(el)
    return out


def _pin_line(el, side) -> str:
    c = side["counts"]
    if side.get("grid") is False:       # R56: no grid (a table of words or drawn forms): boxed by hand or by the reading only
        n = len(side["cells"]) + len(side.get("unboxed") or [])
        boxed = len(side["cells"])
        return (f"{el.ref} v{side['version']}: no grid ({side.get('why')}); {boxed} of {n} cells boxed: by hand {c['agent']}, "
                f"by the reading {c.get('reading', 0)}; {n - boxed} without a box (dig-a pin {el.ref}/ROW/COL --box X0 Y0 X1 Y1 --fit, "
                f"or --from-reading when the reading returned boxes)")
    share = f"{c['share']:.1%}" if c["share"] is not None else "no figures"
    return (f"{el.ref} v{side['version']}: figures {c['figures']}, traced {c['traced']} + near {c['near']} + wider {c['wider']} + by hand {c.get('hand', 0)} = {share}; "
            f"differs {c['differs']}, no token {c['no_token']}, OCR noise {c.get('ocr_noise', 0)}; dashes {c['dash']}, blanks {c['blank']}, hand boxes {c['agent']}; "
            f"rows found {side['rows_placed']} of {side['rows']}"
            + (f"; unclaimed lines {c['unclaimed_lines']}" if c.get("unclaimed_lines") else "")
            + ("  [PANELS/CURVE? under 85% of rows found by their own words: the others sit by interpolation, their cells are only grid slots]" if side["rows"] and side["rows_placed"] < 0.85 * side["rows"] else ""))


PIN_ENTRY = "an object with row, col, box|boxes|why|figures"


def _pin_entry_problem(d, st, el=None) -> str | None:
    """What makes one entry of a `pin --from-file` file unusable before anything is recorded (c012): not an object, no row or column,
    none of box|boxes|why|figures, a row or column the element does not have. None: the entry goes to the setters as before."""
    if not isinstance(d, dict):
        return f"{type(d).__name__} {json.dumps(d, ensure_ascii=False)[:40]}: expected {PIN_ENTRY}"
    row, col = d.get("row"), d.get("col")
    if not isinstance(row, str) or not row or not isinstance(col, str) or not col:
        return f"row {row!r}, col {col!r}: expected {PIN_ENTRY}"
    if not any(k in d for k in ("box", "boxes", "why", "figures")):
        return f"{row}/{col} has none of box, boxes, why, figures: expected {PIN_ENTRY}"
    if row == "header":                  # a cell of the printed head, named by the columns it spans (pin.header_key)
        if el is not None:               # as `pin REF/header/KEY` takes it: no head recorded, the pin's traced head (c241)
            return pin.header_refused(el, st, col)
        ids = pin.header_ids(st)
        if col not in ids:
            return pin.header_unknown(st, col)
        return None
    rows = st.get("rows") or {}
    if row not in rows:
        ids = list(rows)
        return f"{row}/{col}: no row {row} (rows are {', '.join(ids[:3])}{'…' + ids[-1] if len(ids) > 3 else ''})"
    if col not in rows[row]:
        return f"{row}/{col}: row {row} has no column {col} (its columns: {', '.join(list(rows[row])[:8])})"
    return None


def _pin_entries(data, st, el=None) -> tuple[list, list]:
    """A --from-file file's entries checked before anything is recorded: ([(index, entry)] to record, ["#i …: what is wrong"]).
    The list form [{row, col, box…}] or the dict form {"ROW/COL": box}; anything else is refused whole."""
    good, bad = [], []
    if isinstance(data, dict):        # {"r001/c01": [x0, y0, x1, y1], …}
        items = []
        for i, (k, v) in enumerate(data.items()):
            row, sep, col = str(k).partition("/")
            if not sep or not row or not col:
                bad.append((i, f"#{i} key {k!r}: expected a ROW/COL key"))
            else:
                items.append((i, {"row": row, "col": col, "box": v}))
    elif isinstance(data, list):
        items = list(enumerate(data))
    else:
        raise FolioError(f"a file of boxes is a JSON list of entries ({PIN_ENTRY}) or an object of ROW/COL keys, not a {type(data).__name__}")
    for i, d in items:
        p = _pin_entry_problem(d, st, el)
        if p:
            bad.append((i, f"#{i} {p}"))
        else:
            good.append((i, d))
    return good, [m for _, m in sorted(bad)]


def _pin_agent(a, ref):
    """Placement as the unit agent's work: boxes it worked out in any way (its own scripts, pin's first pass, the ink, its eyes), in bulk
    from a file, cells it could not box with the reason, and its review of the result on the page."""
    if not ref.element or ref.row:
        raise FolioError("--from-file and --reviewed take an element: SLUG/pN/ELEMENT")
    el = Element(ref).must_exist()
    who = lib.who(a.by)
    if getattr(a, "from_file", None):
        try:
            data = json.loads(Path(a.from_file).read_text())
        except (OSError, ValueError) as e:
            raise FolioError(f"{a.from_file}: not a JSON file of boxes ({e})")
        entries, bad = _pin_entries(data, el.state(), el)     # every entry checked before anything is recorded; the refused ones said below
        n_box = n_why = n_fit = n_fig = 0
        cs = pin.char_size(el.ref.slug, el.ref.page)       # the page's character: a box taller than two lines is not fitted
        for i, d in entries:
            row, col, bx = d.get("row"), d.get("col"), d.get("box")
            parts = d.get("boxes")
            if d.get("figures") is not None:          # the pictures printed inside the cell's text (▣), each its box, in order
                try:
                    pin.set_pictures(el, row, col, d["figures"], who, src="agent-file")       # [box…] or [{"box", "shows", "corresponds"}…]
                    n_fig += len(d["figures"])
                except (FolioError, TypeError, ValueError) as e:
                    bad.append(f"#{i} {row}/{col} pictures: {e}")
                if bx is None and not parts and not d.get("why"):
                    continue
            try:
                if parts:                 # a text printed in pieces (a caption that goes on at the top of the next column): every piece
                    parts = [[float(x) for x in p] for p in parts]
                    if any(not (len(p) == 4 and 0 <= p[0] < p[2] <= 1000 and 0 <= p[1] < p[3] <= 1000) for p in parts):
                        raise FolioError(f"boxes {parts} are not [x0, y0, x1, y1] in permille of the page")
                    bx = [min(p[0] for p in parts), min(p[1] for p in parts), max(p[2] for p in parts), max(p[3] for p in parts)]
                if bx is None:
                    pin.set_unplaced(el, row, col, d.get("why") or "", who)
                    n_why += 1
                    continue
                bx = [float(x) for x in bx]
                if not (len(bx) == 4 and 0 <= bx[0] < bx[2] <= 1000 and 0 <= bx[1] < bx[3] <= 1000):
                    raise FolioError(f"box {bx} is not [x0, y0, x1, y1] in permille of the page")
                extra = {"src": "agent-file", **({"note": str(d["how"])[:200]} if d.get("how") else {}),
                         **({"parts": parts} if parts and len(parts) > 1 else {}),
                         **({"confirmed": str(d["confirmed"])[:200]} if d.get("confirmed") else {})}
                multi = parts and len(parts) > 1 or (cs and bx[3] - bx[1] > 2.2 * cs[1])
                if a.fit and not multi:   # a box of several lines or pieces is kept as given: the fit would shrink it to one run of ink
                    try:
                        bx, extra["fit"] = _fit_hand(el, row, col, bx, quiet=True)
                        n_fit += 1
                    except FolioError:
                        pass
                pin.set_agent_box(el, row, col, bx, who, **extra)
                n_box += 1
            except (FolioError, TypeError, ValueError) as e:
                bad.append(f"#{i} {row}/{col}: {e}")
        say(f"{el.ref}: {n_box} boxes recorded" + (f" ({n_fit} fitted to the ink)" if a.fit else "") + f", {n_why} cells said unplaced with a reason"
            + (f", {n_fig} pictures in text boxed" if n_fig else "")
            + (f"; refused {len(bad)}: {'; '.join(bad[:5])}" if bad else ""))
    pl = pin.placement(el)
    if pl["pictures_missing"]:
        say(f"{el.ref}: pictures in the text (▣) with no box: {'; '.join(pl['pictures_missing'][:5])}")
    if pl["suspect"]:
        say(f"{el.ref}: {len(pl['suspect'])} suspect boxes: {'; '.join(pl['suspect'][:5])}")
    if pl.get("header_small"):
        _say_header_small(el, pl)
    if pl.get("elsewhere"):
        say(f"{el.ref}: for you to look at (nothing is refused): {len(pl['elsewhere'])} hand boxes stand apart from where the print's words spell "
            f"their text: {'; '.join(pl['elsewhere'][:5])}. If the words are right, take the hand box back (dig-a pin REF/ROW/COL --clear).")
    say(f"{el.ref}: {pl['boxed']} cells boxed, {pl['unplaced']} unplaced with a reason, {len(pl['missing'])} with neither"
        + (f" ({', '.join(pl['missing'][:8])}{'…' if len(pl['missing']) > 8 else ''})" if pl["missing"] else "")
        + (f"; off the page: {', '.join(pl['off_page'][:4])}" if pl["off_page"] else ""))
    if getattr(a, "reviewed", None):
        ev = pin.review_placement(el, a.reviewed, who)
        say(f"{el.ref}: placement reviewed at v{ev['version']} ({ev['boxed']} boxed, {ev['unplaced']} unplaced)")
    elif not pl["missing"]:
        say(f"look at it on the page (dig-a view {el.ref} --cells), then: dig-a pin {el.ref} --reviewed \"what you looked at, what you found\"")


def cmd_pin(a):
    ref = Ref.parse(a.ref).need("page")
    if getattr(a, "faults", False):          # read-only: what hand-in would refuse about the boxes of this element or page
        from .element import all_elements as _all
        from .items import working as _working
        els = [Element(ref).must_exist()] if ref.element else list(_all(ref.slug, pages={ref.page}))
        n = 0
        for el in els:
            st = el.state()
            if not st["rows"] or st.get("retired") or _working(el, st):
                continue
            pl = pin.placement(el)
            lines = ([f"no box and no reason: {m}" for m in pl["missing"]] + [f"off the page: {m}" for m in pl["off_page"]]
                     + [f"suspect: {m}" for m in pl["suspect"]] + [f"picture with no box: {m}" for m in pl["pictures_missing"]]
                     + [f"picture box: {m}" for m in pl.get("pictures_off") or []]
                     + ([] if pl["reviewed"] or pl["missing"] else ["nobody looked at the boxes since they last changed"]))
            n += len(lines)
            lines += [f"for you to look at (not refused): {h['said']}" for h in pl.get("header_small") or []]
            say(f"{el.ref}: {pl['boxed']} cells boxed, {pl['unplaced']} unplaced with a reason" + ("; nothing to fix" if not lines else ""))
            for ln in lines:
                say(f"  {ln}")
        say(f"{n} placement faults" + (" (look: dig-a view REF --cells; fix: dig-a pin REF --from-file FILE, or REF/ROW/COL --box; a right "
                                       "box flagged as suspect: \"confirmed\": \"why\" in the file)" if n else ""))
        return
    if ref.row:                       # a box given by hand for one cell wins over every token
        if not ref.col or not a.box and not a.clear and not getattr(a, "auto", False):
            raise FolioError("a hand box is for one cell: dig-a pin SLUG/pN/ELEMENT/ROW/COL --box X0 Y0 X1 Y1, or --auto (from its row and column), "
                             "or --clear to take it back")
        el = Element(ref).must_exist()
        if getattr(a, "auto", False) and not a.box and not a.clear:
            side = pin.load(el)
            if not side or side["stale"]:
                raise FolioError(f"{el.ref} is not pinned at its current version: dig-a pin {el.ref.slug}/p{el.ref.page}/{el.ref.element} first")
            bx = pin.auto_box(side, ref.row, ref.col, el.state())
            say(f"box from the traced cells of {ref.row} (height) and {ref.col} (x-range): {bx}; look at it (dig-a view {ref} --cells)")
        else:
            bx = None if a.clear else _box(a)
        extra = {}
        if getattr(a, "fit", False) and bx:       # c009: the rough box drawn round the figure, made tight on its ink
            try:
                bx, extra["fit"] = _fit_hand(el, ref.row, ref.col, bx, auto=getattr(a, "auto", False) and not a.box)
            except pin.DotFit as e:                # c028: a speck is not the print; the box as drawn is kept
                say(str(e))
        ev = pin.set_agent_box(el, ref.row, ref.col, bx, lib.who(a.by), **extra)
        say(f"{'took back the hand box of' if a.clear else 'recorded your box for'} {ref}" + ("" if a.clear else f": {ev['box']} (it wins over any token; it stays through a new pin)"))
        return
    if getattr(a, "from_file", None) or getattr(a, "reviewed", None):
        return _pin_agent(a, ref)
    if getattr(a, "from_reading", None):       # R56: the boxes a reading returned for its cells, recorded as their boxes
        el = Element(ref).must_exist()
        st = el.state()
        rid = st["base"] if a.from_reading == "base" else a.from_reading
        got = pin.reading_cell_boxes(el, st, rid)
        pics = pin.reading_cell_pictures(el, st, rid)
        for (row, col), bs in pics.items():          # the pictures the reading boxed inside its text (▣)
            pin.set_pictures(el, row, col, bs, lib.who(a.by), src=f"reading:{rid}")
        if pics:
            say(f"{el.ref}: boxes of {sum(len(b) for b in pics.values())} pictures in the text recorded from reading {rid}")
        if not got and pics:
            return
        if not got:
            raise FolioError(f"reading {rid} of {el.ref} returned no box for any cell that stands now")
        n, fitted, failed = 0, 0, []
        for (row, col), bx in sorted(got.items()):
            extra = {}
            if a.fit:
                try:
                    bx, extra["fit"] = _fit_hand(el, row, col, bx, quiet=True)
                    fitted += 1
                except FolioError as e:
                    failed.append(f"{row}/{col}: {e}")
            pin.set_agent_box(el, row, col, bx, lib.who(a.by), src=f"reading:{rid}", **extra)
            n += 1
        say(f"{el.ref}: {n} cell boxes from reading {rid} recorded" + (f", {fitted} fitted to the ink" if a.fit else "")
            + (f"; not fitted (kept as the reading gave them): {'; '.join(failed[:6])}" if failed else "")
            + f". They count as boxed by the reading, not traced; dig-a pin {el.ref} shows them")
        return
    if a.ocr or (not a.status and words.load_words(ref.slug, ref.page) is None):
        # a page never OCRed is OCRed first (French c125: `dig-a ocr` had to be run by hand before every pin; R5)
        if not a.ocr:
            say(f"{ref.slug}/p{ref.page} has no word boxes yet: running dig-a ocr on it first")
        cmd_ocr(argparse.Namespace(source=ref.slug, pages=[str(ref.page)], engine=a.engine, force=False, rough=False, dpi=None, workers=4))
    els = [Element(ref).must_exist()] if ref.element else _live_tables(ref.slug, ref.page, None)
    # notes, footnotes and heads, typed as text or as a table of words (key | text), are pinned line by line (c113)
    texts = [] if ref.element or a.status else [e for e in all_elements(ref.slug, pages=[ref.page])
                                                if e.state()["rows"] and pin.text_like(e, e.state()) and not re.match(r"raw|scratch|trial|tmp", e.ref.element, re.I)]
    els = [e for e in els if not (e.ref.element and pin.text_like(e, e.state()))] if not ref.element else els
    if ref.element and pin.text_like(els[0], els[0].state()):
        texts, els = els, []
    for el in texts:      # R2: notes, footnotes and heads get the box of the printed lines that spell each of their lines
        try:
            side = pin.pin_text(el, words.parse_engines(a.engine) if a.engine else None, a.by)
        except FolioError as e:
            say(f"{el.ref}: {e}")
            continue
        say(f"{el.ref} v{side['version']}: {side['rows_placed']} of {side['rows']} text lines boxed on the printed lines that spell them")
    if not els:
        if texts:
            return
        raise FolioError(f"no table element at {ref}")
    for el in els:
        if not el.state()["rows"]:
            say(f"{el.ref}: no rows, nothing to pin")
            continue
        if a.status:
            side = pin.load(el)
            say(_pin_line(el, side) + ("  [STALE: the element changed since]" if side["stale"] else "") if side else f"{el.ref}: not pinned")
            pl = pin.placement(el)
            if pl["boxed"] or pl["unplaced"]:
                say(f"  placement: {pl['boxed']} boxed, {pl['unplaced']} unplaced with a reason, {len(pl['missing'])} with neither, "
                    f"{len(pl['suspect'])} too small for their text; " + ("reviewed" if pl["reviewed"] else "not reviewed since the last change"))
            continue
        try:
            side = pin.pin_element(el, words.parse_engines(a.engine) if a.engine else None, a.by)
        except FolioError as e:
            if ref.element:
                raise
            say(f"{el.ref}: {e}")
            continue
        say(_pin_line(el, side))
        _say_header_small(el)
        if a.list:
            for c in pin.untraced(side):
                v = el.state()["rows"][c["row"]].get(c["col"])
                say(f"    {c['status']:<8} {el.ref}/{c['row']}/{c['col']} settled {v!r}" + (f": {_noise_say(c)}" if c["status"] == "ocr_noise" else f", page has {c['token']!r}" if c.get("token") else "")
                    + (f"  ink: {c['ink']}" if c.get("ink") else ""))
    if not a.status:
        say("a box is a place to look, not proof; a hand box (dig-a pin REF/row/col --box …) wins; the sidecar goes stale when the element changes")


def _say_header_small(el, pl=None):
    """R78: head cells boxed on less than their letters need, said where the agent pins (nothing is refused): box them by hand
    (pin REF/header/KEY --box …) or answer them on the unit's list (dig-a looked)."""
    try:
        pl = pin.placement(el) if pl is None else pl
    except Exception:          # noqa: BLE001
        return
    hs = pl.get("header_small") or []
    if hs:
        say(f"{el.ref}: for you to look at (nothing is refused): {len(hs)} head cells boxed on part of their print: "
            + "; ".join(h["said"] for h in hs[:5]) + (" …" if len(hs) > 5 else "")
            + f". Box one where it is printed: dig-a pin {el.ref}/header/KEY --box X0 Y0 X1 Y1 (\"confirmed\" in a --from-file entry keeps a right one)")


def _fit_hand(el: Element, row: str, col: str, bx, auto: bool = False, quiet: bool = False):
    """A hand (or reading) box made tight on the ink: on a figure, checked against its digits by the page's traced figures (pin.fit_box);
    on anything else, or where the page has no traced figure to measure by (a table of words or drawn forms), the box round its ink."""
    side = pin.load(el)
    v = (el.state()["rows"].get(row) or {}).get(col) or ""
    pad = 0.25 * ((side or {}).get("pitch") or 10) if auto else 0
    rough = [bx[0] - pad, bx[1] - 0.3 * pad, bx[2] + pad, bx[3] + 0.3 * pad]
    if side and not side["stale"] and pin.isfig(v.strip(), numfmt.of(el.ref.slug)) and side.get("grid") is not False:
        try:
            out, fit = pin.fit_box(el, side, row, col, rough)
            if not quiet:
                say(f"fitted to the ink in {[round(x, 1) for x in rough]}: {out} ({fit['glyphs']} glyphs for {fit['digits']} digits)")
            return out, fit
        except FolioError as e:
            if "no traced figure" not in str(e):
                raise
    val = str(((el.state()["rows"].get(row) or {}).get(col)) or "") if row and col else ""
    out, fit = pin.fit_ink(el, rough, words_in_it=len(val.split()) > 1, value=val)
    if not quiet:
        say(f"fitted to the ink in {[round(x, 1) for x in rough]}: {out}")
    return out, fit


def _repin_plan(slugs: list[str]) -> list[dict]:
    """The pages to bring up to the current tools, in the order to do them: pages of done units with no layout, no word boxes, or an
    element never pinned, and pages whose pins are out of date (pin.PIN_CODE). A page tried with the current code and still short
    (no grid found, say) is in the book's ledger (cache/SLUG/repin.json) and not tried again. Order: pages the maintainer commented
    on, then the most recently done units' pages, then the rest."""
    from . import harness as H
    from . import viewer
    out = []
    for slug in slugs:
        try:
            _, st, _ = H.state(slug)
        except Exception:          # noqa: BLE001  (a book with no harness: only its out-of-date pins)
            st = {}
        done = {}
        for u in st.values():
            if u["state"] == "done":
                for pg in u["unit"].get("pages") or []:
                    done[int(pg)] = max(done.get(int(pg), ""), u.get("at") or "")
        els: dict[int, list] = {}
        for log in viewer._logs(slug):
            el = viewer._element(slug, log)
            sm = viewer.summarize(el, deep=False)
            if not sm or sm["retired"] or not sm["rows"] or re.match(r"raw|scratch|trial|tmp", sm["element"], re.I):
                continue
            if sm["kind"] in ("table", "text"):
                els.setdefault(el.ref.page, []).append(el)
        old = {p for _, p, _ in pin.outdated(slug)}
        ledger = lib.read_json(lib.home() / "cache" / slug / "repin.json") or {}
        commented = {int(c["page"]) for c in lib.read_jsonl(lib.source_dir(slug) / "comments.jsonl") if c.get("page")}
        for pg in sorted(set(done) | old):
            why = []
            if pg in old:
                why.append("pins out of date")
            if pg in done:
                if words.load_layout(slug, pg) is None:
                    why.append("no layout")
                if words.load_words(slug, pg) is None:
                    why.append("no word boxes")
                unpinned = [e.ref.element for e in els.get(pg, []) if not pin.sidecar_path(e).exists()]
                if unpinned:
                    why.append("never pinned: " + " ".join(unpinned))
            if not why or (ledger.get(str(pg)) or {}).get("code", 0) >= pin.PIN_CODE:
                continue
            out.append({"slug": slug, "page": pg, "why": why, "elements": len(els.get(pg, [])),
                        "rank": (0 if pg in commented else 1 if pg in done else 2, "" if pg not in done else done[pg])})
    out.sort(key=lambda r: (r["rank"][0], [-ord(ch) for ch in r["rank"][1]], r["slug"], r["page"]))
    return out


def cmd_pin_fit(a):
    """c009: the figures with no box of their own (no word, or only OCR noise) boxed on their ink over the stored pins made by the previous
    pin code, without a re-pin; per book before / after. --write stores it (and marks the sidecar current)."""
    ref = Ref.parse(a.source) if a.source else None
    res = pin.fit_stored(ref.slug if ref else None, element=ref.element if ref else None, page=ref.page if ref else None, write=a.write,
                         paddle=a.paddle, say=say if a.list else None)
    for book, c in sorted(res.items()):
        say(f"{book}: {c['sidecars']} pins of {pin.FIT_CODE - 1} -> {pin.FIT_CODE}; figures with no box of their own {c['before']} -> {c['after']} "
            f"(read in the close-up {c['traced'] - c['glyphs']}, by the page's own digits {c['glyphs']}, a 1 by its shape {c['stroke']}; "
            f"boxed on ink, not read {c['ink']}; no plausible ink {c['none']})"
            + (f"; stale {c['stale']}, older code {c['older code']} (dig-a repin)" if c['stale'] or c['older code'] else "")
            + (f"; earlier fits judged again {c['rejudged']}, {c['unboxed again']} boxes taken back" if c["rejudged"] else "")
            + (f"; written {c['written']}" if a.write else ""))


def cmd_pin_widen(a):
    """PIN_CODE 6 over the stored pins, no re-pin: a figure printed in digit groups whose word's box holds only its last group is boxed
    over all of them on the ink, or said short (a placement fault); per book. --write stores it and marks the sidecars current."""
    ref = Ref.parse(a.source) if a.source else None
    res = pin.widen_stored(ref.slug if ref else None, element=ref.element if ref else None, page=ref.page if ref else None, write=a.write,
                           say=say if a.list else None)
    for book, c in sorted(res.items()):
        say(f"{book}: {c['sidecars']} pins -> code {pin.PIN_CODE}; boxes widened over their digit groups {c['grown']}, said short {c['short']}"
            + (f"; stale {c['stale']}, older code {c['older code']} (dig-a repin)" if c['stale'] or c['older code'] else "")
            + (f"; written {c['written']}" if a.write else ""))
    if not a.write:
        say("nothing written: --write stores it")


def cmd_pin_order(a):
    """Retired 2026-11-14: the order rules are a per-book option now (source.json "pin_order"), not a catch-up over every book."""
    raise FolioError("the order rules are a per-book option now: a book's agent sets \"pin_order\": true in its source.json, with evidence "
                     "from its pages, and re-pins those pages (dig-a pin / repin); nothing is caught up over every book")

def cmd_pin_noise(a):
    """R49: the noise rule over the stored pins, no OCR. Lists per book what it moves; --write stores it in the sidecars (under a
    harness run, --write touches only the run's own unit pages, like every other write command; a maintainer or a project/step run
    still writes the whole book)."""
    from . import runner
    pages = None
    if a.write:
        run, _ = runner.active_run()
        if run and run["kind"] in ("unit", "refresh", "comments"):
            from . import harness as H
            pages = set(run.get("pages") or next((u for u in H.load(run["slug"])["unit"] if u["id"] == run["unit"]), {}).get("pages") or [])
    res = pin.renoise_all(a.source, write=a.write, pages=pages)
    for book, c in sorted(res.items()):
        parts = [f"{s}: {c[f'{s} before']} -> {c[f'{s} before'] - c[f'{s} -> ocr_noise']} kept, {c[f'{s} -> ocr_noise']} noise"
                 for s in pin.NOISE_STATUSES if c[f"{s} before"]]
        say(f"{book}: " + "; ".join(parts) + (f"; {c['written']} sidecars written" if a.write else ""))
    if not a.write:
        say("nothing written: the viewer, check and harness apply the rule when they load a pin anyway; --write stores it")


def explain_open_sums(slug: str, write: bool = False, by: str = "dig-a explain-sums") -> dict:
    """R50: dig-a's attempt to explain each open sum doubt of a book (explain.attempt), recorded on the doubt with --write.
    Returns {open, explained, ambiguous, none, stale, written, items}. A doubt whose sum no longer fails is counted stale and
    left for the next `dig-a check`."""
    dec = numfmt.of(slug)                 # how the book prints its figures (R80)
    tol = lib.source(slug).get("sum_tolerance")
    out = {"open": 0, "explained": 0, "ambiguous": 0, "none": 0, "stale": 0, "written": 0, "items": []}
    out["norel"] = 0
    for el in all_elements(slug):
        issues = el.open_issues()
        open_sums = [i for i in issues if i.get("found_by") == "check:sum"]
        others = [i for i in issues if explain.raised_elsewhere(i)]
        if not open_sums and not others:
            continue
        st = el.state()
        rels = checks.table_sums(st, dec, tol)
        side = explain.pin_cells(pin.load(el, st)) if pin.sidecar_path(el).exists() else {}
        # a sum doubt an agent or a book's script raised (Mappas c010, French c138/c218/c222): tried on the sum it is about
        for i, att in _attempt_others(el, st, others, rels, dec, side):
            out["open"] += 1
            kind = "norel" if att.get("norel") else "explained" if att["explain"] else "ambiguous" if any(c["kind"] in ("digit", "length", "swap", "lines") for c in att["candidates"]) else "none"
            out[kind] += 1
            out["items"].append({"ref": f"{el.ref}/{i.get('row')}/{i.get('col')}", "issue": i["id"], "outcome": kind, "said": att["said"],
                                 "explain": att["explain"]})
            if write and el.explain(i["id"], att, by):
                out["written"] += 1
        for i in open_sums:
            out["open"] += 1
            d = i.get("detail") or {}
            hit = next(((r, b) for r in rels for b in r["bad"] if b["row"] == i.get("row") and b["col"] == i.get("col")
                        and r["axis"] == d.get("axis", r["axis"]) and (not d.get("members") or r["members"] == d["members"])), None)
            hit = hit or next(((r, b) for r in rels for b in r["bad"] if b["row"] == i.get("row") and b["col"] == i.get("col")), None)
            if not hit:
                out["stale"] += 1
                continue
            att = explain.attempt(st, hit[0], hit[1], rels, dec, side, lambda x, y: el.readings_of_cell(x, y, st))
            kind = "explained" if att["explain"] else "ambiguous" if any(c["kind"] in ("digit", "length", "swap", "lines") for c in att["candidates"]) else "none"
            out[kind] += 1
            out["items"].append({"ref": f"{el.ref}/{i.get('row')}/{i.get('col')}", "issue": i["id"], "outcome": kind, "said": att["said"],
                                 "explain": att["explain"]})
            if write and el.explain(i["id"], att, by):
                out["written"] += 1
    return out


def _attempt_others(el, st, others: list[dict], rels: list[dict], dec, side: dict) -> list[tuple[dict, dict]]:
    """[(doubt, attempt)] for the open sum doubts dig-a's check did not raise (explain.attempt_doubt), on the cells as restored by
    other print (R92: a held cell a claim settles counts with its value)."""
    if not others:
        return []
    from .element import with_restored
    rst = with_restored(st, el)
    return [(i, explain.attempt_doubt(rst, i, rels, dec, side, lambda x, y: el.readings_of_cell(x, y, st))) for i in others]


def cmd_explain_sums(a):
    """R50: try to explain the open sum doubts of every book (or one): a look-alike digit, a digit dropped or added, a line
    counted twice or left out, a gap carried from the lines a total adds, a note. Lists per book; --write records the
    attempt on each doubt, where the viewer shows it. Nothing in the content changes."""
    import time as _t
    slugs = [lib.source(a.source)["slug"]] if a.source else sorted(d.name for d in (lib.home() / "sources").iterdir() if (d / "source.json").exists())
    for slug in slugs:
        t = _t.time()
        r = explain_open_sums(slug, write=a.write, by=lib.who(a.by or "dig-a explain-sums"))
        if not r["open"]:
            continue
        say(f"{slug}: {r['open']} open sum doubts: {r['explained']} with one explanation, {r['ambiguous']} with several, {r['none']} with none"
            + (f", {r['norel']} raised by hand or a script that dig-a could not try (no sum of it found on the page, or a figure in it not fully read)" if r.get("norel") else "")
            + (f", {r['stale']} no longer failing (next check settles them)" if r["stale"] else "")
            + (f"; {r['written']} recorded" if a.write else "") + f"  ({_t.time() - t:.1f} s)")
        if a.list:
            for it in r["items"]:
                say(f"  {it['ref']} {it['issue']} [{it['outcome']}]: {it['said'][:240]}")
    if not a.write:
        say("nothing written: --write records each attempt on its doubt (dig-a check does the same for the tables it checks)")


def cmd_repin(a):
    """Bring pages up to the current tools: layout, word boxes and pins (tables, heads, notes, prose), in batches under the GPU lock.
    Without --run it lists what is left. It can stop at any time: a page done is not in the list any more, and a page tried with the
    current code that is still short goes in the book's ledger and is not tried again."""
    import collections as _c
    import time as _t
    slugs = [lib.source(a.source)["slug"]] if a.source else sorted(d.name for d in (lib.home() / "sources").iterdir() if (d / "source.json").exists())
    plan = _repin_plan(slugs)
    by_book = _c.Counter(r["slug"] for r in plan)
    say(f"{len(plan)} pages to bring up to the current tools (pin code {pin.PIN_CODE})" + (": " + ", ".join(f"{s} {n}" for s, n in by_book.items()) if plan else ""))
    if not a.run:
        for r in plan[: a.limit or 40]:
            say(f"  {r['slug']}/p{r['page']}: {'; '.join(r['why'])}")
        if len(plan) > (a.limit or 40):
            say(f"  … and {len(plan) - (a.limit or 40)} more")
        if plan:
            say("dig-a repin [SOURCE] --run does them in this order (layout and word boxes with what runs here: the GPU under its lock, else the CPU; "
                "`dig-a doctor` lists it); it can be stopped and run again")
        return
    plan = plan[: a.limit or None]
    t0, n = _t.time(), 0
    for k in range(0, len(plan), a.batch):
        chunk = plan[k:k + a.batch]
        pin.close_reader()
        for slug in dict.fromkeys(r["slug"] for r in chunk):
            pages = [r["page"] for r in chunk if r["slug"] == slug]
            lay = [p for p in pages if words.load_layout(slug, p) is None]
            if lay:
                t1 = _t.time()
                try:
                    done = words.run_layout(slug, lay, "v3", say=say)
                except Exception as e:          # noqa: BLE001  (a failed batch is said and the pins go on)
                    done = {}
                    say(f"{slug}: layout of {len(lay)} pages failed: {e}")
                say(f"{slug}: layout of {len(done)} of {len(lay)} pages in {_t.time() - t1:.0f} s")
            ocr = [p for p in pages if words.load_words(slug, p) is None]
            if ocr:
                t1 = _t.time()
                try:
                    cmd_ocr(argparse.Namespace(source=slug, pages=[",".join(map(str, ocr))], engine=None, force=False, rough=False, dpi=None, workers=4))
                except Exception as e:          # noqa: BLE001
                    say(f"{slug}: word boxes of {len(ocr)} pages failed: {e}")
                say(f"{slug}: word boxes of {len(ocr)} pages in {_t.time() - t1:.0f} s")
            ledger_path = lib.home() / "cache" / slug / "repin.json"
            for p in pages:
                t1, note, ok = _t.time(), "", True
                r = next(x for x in chunk if x["slug"] == slug and x["page"] == p)
                if r["elements"] and words.load_words(slug, p) is not None:
                    try:
                        cmd_pin(argparse.Namespace(ref=f"{slug}/p{p}", engine=None, ocr=False, status=False, list=False, box=None, clear=False,
                                                   auto=False, by=a.by))
                    except Exception as e:      # noqa: BLE001  (one page's failure never stops the batch)
                        ok, note = False, str(e)[:200]
                        say(f"{slug}/p{p}: {note}")
                    finally:
                        pin.close_reader()      # the second look holds the GPU lock until closed: free it for the next batch
                ledger = lib.read_json(ledger_path) or {}
                ledger[str(p)] = {"code": pin.PIN_CODE, "at": lib.now(), "sec": round(_t.time() - t1, 1), "ok": ok, "why": r["why"], **({"note": note} if note else {})}
                words._write_compact(ledger_path, ledger)
                n += 1
                el_min = (_t.time() - t0) / 60
                say(f"[{n}/{len(plan)}] {slug}/p{p} in {_t.time() - t1:.0f} s; {el_min:.1f} min so far, about {el_min / n * (len(plan) - n):.0f} min left")
    say(f"brought {n} pages up to the current tools in {(_t.time() - t0) / 60:.1f} min; {len(_repin_plan(slugs))} left")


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
    for m in lib.read_map(slug):
        line = f"{m['kind']} {m.get('label') or ''} — {m['title']} (printed p.{m.get('printed_page') or '?'})"
        pages = m.get("pdf_pages") or []
        if rx.search(line) and (not a.pages or any(lo <= p <= hi for p in pages)):
            hits.append((pages[0] if pages else 0, f"{slug}/p{pages[0]}" if pages else f"{slug} map {m['id']} (pdf page not yet found: dig-a map-resolve)", "map", line))
    for p, r in lib.page_facts(slug).items():
        if lo <= p <= hi and r.get("heading") and rx.search(r["heading"]):
            hits.append((p, f"{slug}/p{p}", "skim", f"{r['kind']}: {r['heading']}"))
    if s["text_layer"]:
        for p, lines in pdf.survey(slug).items():
            if lo <= int(p) <= hi and int(p) not in read_pages:
                hits += [(int(p), f"{slug}/p{p}", "text layer", l) for l in lines if rx.search(l)]
    else:
        from . import printrefs as _pr
        missing = [p for p in _pr.searchable(slug)[2] if lo <= p <= hi]
        if missing and getattr(a, "whole", False):       # R69: the pages nobody could search are read by the local OCR now, once (kept)
            import time as _t
            t0 = _t.time()
            n_ocr = pdf.ocr_run(slug, missing, getattr(a, "workers", None) or 4, lambda i, of: print(f"  OCR {i}/{of} pages", file=sys.stderr) if i % 20 == 0 else None)
            say(f"read {n_ocr} pages with the local OCR to search them ({_t.time() - t0:.0f} s; kept: the next search needs none)")
            missing = [p for p in _pr.searchable(slug)[2] if lo <= p <= hi]
        done = sorted(p for p in range(lo, hi + 1) if p not in missing)
        for p in done:
            if p not in read_pages:
                hits += [(p, f"{slug}/p{p}", "ocr", l) for l in _pr.page_text_lines(slug, p) if rx.search(l)]
    for page, ref, quality, line in sorted(hits)[:a.max]:
        say(f"{ref}   [{quality}]   {line[:160]}")
        n += 1
    if len(hits) > n:
        say(f"… {len(hits) - n} more (narrow with --pages A B, or raise --max)")
    if not s["text_layer"]:
        say(f"note: a scan with no text layer. Searched: the map, {len(lib.page_facts(slug))} skimmed headings, {len(done)} pages of local OCR "
            f"and {len(read_pages)} pages read as text, of {s['pdf_pages']}. "
            + (f"{len(missing)} pages could not be searched: add --whole to read them with the local OCR first (once; no model tokens). " if missing else "Every page was searched. ")
            +
            f"If the map is thin, find and read the contents pages (dig-a sheet, dig-a read … --as contents, dig-a map-from)")
    elif not hits:
        say("nothing found. The text layer is rough OCR: try a shorter or looser pattern, or read the contents pages")


def _box(a):
    """A box is x0 y0 x1 y1 in permille of the page: 0 is the left/top edge, 1000 the right/bottom edge; or `region:N[+PAD]`, region N of
    the page's stored layout (dig-a layout), padded by PAD permille (8 by default: the trial read tables from V3 boxes + 8).
    Anything else is said plainly (French dev-148: 'box max 1000' showed up as a bare library traceback, and a box in pixels as a blank image)."""
    if not getattr(a, "box", None):
        return None
    if len(a.box) == 1:
        m = re.fullmatch(r"region:(\d+)(?:\+(\d+(?:\.\d+)?))?", a.box[0])
        if not m:
            raise FolioError(f"box {a.box[0]!r}: give x0 y0 x1 y1 (permille of the page) or region:N from diga layout")
        ref = Ref.parse(a.ref).need("page")
        return words.region_box(ref.slug, ref.page, int(m.group(1)), float(m.group(2) or 8))
    if len(a.box) != 4:
        raise FolioError("a box is four numbers x0 y0 x1 y1 (permille of the page), or region:N")
    b = [float(v) for v in a.box]
    if any(v < 0 or v > 1000 for v in b):
        raise FolioError(f"box {' '.join(map(str, a.box))}: every value is permille of the page, 0 to 1000 (0 = left/top edge, 1000 = right/bottom edge), "
                         f"not pixels or percent. Clip it to the page: {' '.join(str(round(min(1000.0, max(0.0, v)), 1)).rstrip('0').rstrip('.') for v in b)}")
    if b[0] >= b[2] or b[1] >= b[3]:
        raise FolioError(f"box {' '.join(map(str, a.box))}: the order is x0 y0 x1 y1 (left, top, right, bottom) and x0 < x1, y0 < y1")
    return b


def cmd_text(a):
    ref = Ref.parse(a.ref).need("page")
    el = Element(Ref(ref.slug, ref.page, "text"))
    if not el.exists():
        s = lib.source(ref.slug)
        reader = a.reader or ("textlayer" if s["text_layer"] else "ocr")
        cols, rows, method, notes = readers.read(reader, ref.slug, ref.page, "text", _box(a), a.hint)
        el.add_reading("text", cols, rows, method, lib.who(a.by or f"dig-a text ({reader})"), box=_box(a), notes=notes)
    elif a.reader:
        return _reread(el, a.reader, a.hint, lib.who(a.by), a.adopt)
    _show(el, None, False)


def _warn_shape(cols, rows, method=None):
    """Say so when a reading's shape is implausible, so nobody has to notice it by eye (a page read as 575 one-character rows)."""
    cells = [(r["cells"].get(c["id"]) or "").strip() for r in rows for c in cols]
    filled = [v for v in cells if v]
    if len(rows) > 150:
        say(f"WARNING: {len(rows)} rows: far more than a printed page holds; the reading is probably broken (reread it)")
    # a dash is a printed cell of one character, not a sign of a broken reading (Indisch c101: dash-heavy tables matched 98% and were warned)
    one = [v for v in filled if len(v) == 1 and v not in "-—–‒−_.…x×"]
    if filled and len(one) > 0.6 * len(filled) and len(filled) > 40:
        say("WARNING: most cells hold a single character (not a dash); the reading is probably broken (reread it)")
    if rows and len(cols) > 1 and sum(1 for r in rows if not any((r["cells"].get(c["id"]) or "").strip() for c in cols[1:])) > 0.5 * len(rows):
        say("WARNING: more than half the rows have no figures; check the column layout")
    ragged = (method or {}).get("ragged_rows") or {}
    if ragged:
        short = [f"{r} ({n} of {method.get('columns_declared')})" for r, n in ragged.items() if n < (method.get("columns_declared") or 0)]
        say(f"WARNING: {len(ragged)} rows came back with a different number of cells than the {method.get('columns_declared')} columns (padded with blanks or cut): "
            + ", ".join(list(map(str, short or ragged))[:8]) + (" …" if len(ragged) > 8 else "") + ". A cell may have been dropped: dig-a check raises a doubt on each short row")
    if len(rows) >= 5 and len(cols) > 1 and not any(re.search(r"\d{2,}", (r["cells"].get(c["id"]) or "")) for r in rows for c in cols[1:]):
        say("WARNING: no row holds a figure of two digits or more: the reader read labels, not the table (reread it, or check the box)")


def _labels_hint(ref_text: str | None) -> str | None:
    """The printed lines of another element, in order, as a hint: on facing pages the right page
    has the same lines as the left, so telling the reader them fixes the shape it most often gets wrong."""
    if not ref_text:
        return None
    el = Element(Ref.parse(ref_text)).must_exist()
    st = el.state()
    labels = [label_of(st["columns"], c, numfmt.of(el.ref.slug)) or "(a line with no label)" for c in st["rows"].values()]
    return (f"This page has exactly {len(labels)} printed lines, in this order (as on the facing page {el.ref}; "
            f"the names there may be in another language): " + " | ".join(labels)
            + ". Give one row per line, in this order, even where a line is blank on this page.")


def cmd_read(a):
    ref = Ref.parse(a.ref).need("page")
    by = lib.who(a.by)
    el = Element(Ref(ref.slug, ref.page, a.name))
    if el.exists():
        if el.state().get("retired"):
            raise FolioError(f"{el.ref} was retired ({el.state()['retired']}); its name stays with its history. "
                             f"Read under another name (--as {el.ref.element}2), or put it back: dig-a retire {el.ref} --undo --reason …")
        ev = el.events()
        first = next((e for e in ev if e["event"] == "reading"), ev[0])
        last = ev[-1]
        raise FolioError(f"{el.ref} has been read already (first reading by {first.get('by')} on {str(first.get('at'))[:10]}, "
                         f"now v{el.version()}, {len(el.state()['rows'])} rows; last event {last['event']} by {last.get('by')}): "
                         f"look at it with dig-a show, compare rather than read again; dig-a reread {el.ref} adds another reading to compare")
    hint = "\n".join(h for h in ((Path(a.hint_file).read_text().strip() if a.hint_file else None), a.hint, _labels_hint(a.labels_from)) if h) or None
    if getattr(a, "blocks", False):
        return _read_blocks(ref.slug, ref.page, a.name, a.reader, _box(a), hint, by, no_tables=a.no_tables)
    if getattr(a, "contents", False):
        return _read_contents(Element(Ref(ref.slug, ref.page, a.name)), a.reader, _box(a), hint, by)
    import time
    t0 = time.time()
    cols, rows, method, notes = readers.read(a.reader, ref.slug, ref.page, a.kind, _box(a), hint, rotate=a.rotate)
    took = time.time() - t0
    if a.labels_from:
        method["labels_from"] = a.labels_from
    if a.number_columns:
        number_columns(cols, rows, method)
    el.add_reading(a.kind, cols, rows, method, by, box=_box(a), notes=notes)
    _warn_shape(cols, rows, method)
    say(f"{el.ref}: read by {method['reader']} ({method.get('model')}), {len(rows)} rows x {len(cols)} columns, {took:.0f} s")
    say(f"  box {_box(a) or 'whole page'} (permille of the page; see it: dig-a view {ref.slug}/p{ref.page} --box … or --grid)")
    if notes:
        say(f"  the reader notes: {notes}")
    say(f"next: dig-a show {el.ref} · dig-a check {el.ref}")
    if a.kind == "table":
        _remind_to_measure(ref.slug, by)


def number_columns(cols: list[dict], rows: list[dict], method: dict, name_label: bool = False) -> None:
    """--number-columns: the reading's columns become label, c01, c02 … in place, and what the reading keyed by column moves with them
    (iia-1938-39 c050: the keys set aside beside the figures stayed under '1928_29_1932_33' while the column became c01, so every one
    stood under a column the table does not have and refs could not address it)."""
    ids = {}
    for i, c in enumerate(cols):
        new = "label" if i == 0 else f"c{i:02d}"
        ids[c["id"]] = new
        if name_label and i == 0:
            c["name"] = "label"
        c["id"] = new
    for r in rows:
        r["cells"] = {ids.get(k, k): v for k, v in r["cells"].items()}
        if r.get("marked"):         # the printed formatting of the row's cells, by column id too
            r["marked"] = {ids.get(k, k): v for k, v in r["marked"].items()}
    for key in ("footnote_keys_moved_out",):
        if method.get(key):
            method[key] = {rid: {ids.get(k, k): v for k, v in marks.items()} for rid, marks in method[key].items()}


def _compare(el: Element, rd: dict, by: str, figures: bool = False, trial: bool = False, imported: bool = False, quiet_trial: bool = False) -> None:
    st = el.state()
    figures = figures or bool(readers.configured().get(rd["method"]["reader"], {}).get("compare_figures_only"))
    d = differences_in_figures(st, rd) if figures else differences(st, rd, numfmt.of(el.ref.slug))
    if figures:
        say("  comparing rows of figures in order; labels are not compared")
    cells = max(1, d["rows_matched"] * d["cols_matched"])
    if not figures and len({c["id"] for c in st["columns"]} & {c["id"] for c in rd["columns"]}) * 2 < min(len(st["columns"]), len(rd["columns"])):
        say("  the two name their columns differently: columns are compared by position (first with first …), not by name")
    say(f"  compared with the current content (v{st['version']}): rows {d['rows_matched']}/{d['rows_current']} matched "
        f"(other has {d['rows_other']}), columns {d['cols_matched']}/{d['cols_current']}, {len(d['diffs'])} cells differ")
    if st["kind"] == "text":
        say(f"  text readings differ line by line as a matter of course; adopt the better one: dig-a adopt {el.ref} {rd['id']} --reason …")
        return
    if trial and quiet_trial:
        # an import that will be adopted at once: the count is all there is to say
        say(f"  differs from the current content in {len(d['diffs'])} cells, {len(d['only_other'])} rows only in the file, {len(d['only_current'])} rows only in the current content")
        return
    if trial:
        # a trial reading never disturbs settled content: its differences are counted and printed, no doubt is raised
        say(f"  TRIAL: {len(d['diffs'])} cells differ, {len(d['only_other'])} rows only in the trial, {len(d['only_current'])} only in the current content; no doubts raised")
        for x in d["diffs"][:40]:
            say(f"    {el.ref}/{x['row']}/{x['col']}: current '{x['current']}', trial '{x['other']}'")
        if len(d["diffs"]) > 40:
            say(f"    … {len(d['diffs']) - 40} more")
        for x in d["only_other"] + d["only_current"]:
            say(f"    row: {x}")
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
    if imported and not raised:
        say(f"  no doubts raised; `dig-a adopt {el.ref} latest --reason …` makes the file the base")
        return
    if imported:
        say(f"  {raised} disagreement doubts raised, one per cell or row where the file differs from the base. They are not errors yet: "
            f"if the file is the better table, `dig-a adopt {el.ref} latest --reason …` makes it the base and clears them (next time `dig-a import … --adopt REASON` does both); "
            f"otherwise look at the page (dig-a view) and dig-a fix or dig-a confirm")
        return
    say(f"  {raised} issues raised. Two readings disagreeing settles nothing: look at the page (dig-a view), then dig-a fix or dig-a confirm")


def _read_blocks(slug: str, page: int, name: str, reader: str, box, hint, by: str, adopt: str | None = None, no_tables: bool = False):
    """R56: the page read as blocks with roles, and every figure as its own element (blocks.py), then placed on the scan (lines.py)."""
    import collections
    import time
    from . import blocks, lines
    t0 = time.time()
    got = blocks.read(reader, slug, page, box, hint, own=name)
    took = time.time() - t0
    res = blocks.store(slug, page, name, got, by, box=box, adopt=adopt)
    el, rd = res["element"], res["text"]
    cols, rows, method, notes = got["text"]
    roles = collections.Counter(r["role"] for r in rows)
    say(f"{el.ref}: read as blocks by {method['reader']} ({method.get('model')}), {len(rows)} blocks ("
        + ", ".join(f"{n} {r}" for r, n in roles.most_common()) + f"), {sum(1 for r in rows if r.get('box'))} with a box, {took:.0f} s; reading {rd['id']}")
    # what this answer lacks, said plainly: the model does not answer alike twice, and a poor answer is a reason to ask again
    lacks = []
    nobox = sum(1 for r in rows if not r.get("box"))
    if nobox:
        lacks.append(f"{nobox} of {len(rows)} blocks came with no place on the page")
    if not any(r.get("path") for r in rows):
        lacks.append("no groups: the page came back as one flat run (right for a plain page; not if you see columns, articles or boxed parts)")
    loose = sum(1 for r in rows if r.get("role") == "table" and not r.get("part"))
    if loose:
        lacks.append(f"{loose} table block{'s' if loose > 1 else ''} not said to be any recorded table")
    try:
        from . import items as _I2
        from .element import all_elements as _allp
        said_ = {str(r.get("part") or "").split("/")[-1] for r in rows if r.get("part")}
        left_ = [o.ref.element for o in _allp(slug, pages={page}) if o.ref.element != name and not o.state().get("retired")
                 and o.state().get("base") and not _I2.rough_layer(o, o.state()) and o.ref.element not in said_]
        if left_:
            lacks.append(f"{len(left_)} recorded part{'s' if len(left_) > 1 else ''} of the page not placed in its build ({', '.join(left_[:8])})")
    except Exception:          # noqa: BLE001
        pass
    if lacks:
        say("  this answer lacks: " + "; ".join(lacks) + ".")
        say(f"  yours to judge. If it matters for this page, ask again: the same command (answers differ), with --hint \"what you see and what "
            f"was missing\", on a region (--box), or with another reader (dig-a readers). Compare the readings (dig-a show REF --reading ID) and "
            f"adopt the best; say what a block is yourself with dig-a block. Two or three tries, then say in the report what still lacks.")
    if el.state()["base"] != rd["id"]:
        say(f"  kept beside the base {el.state()['base']}: dig-a adopt {el.ref} {rd['id']} --reason … (or reread … --blocks --adopt REASON)")
    elif no_tables:
        say("  --no-tables: a table this reading sees that no part holds is left as rows of the text (the unit's list names it)")
    else:
        blocks.make_tables(el, reader, by, say)
        _say_build_asks(el)
    for fel, frd, new in res["figures"]:
        f = frd.get("figure") or {}
        labs = [r for r in frd["rows"] if r.get("role") == "label"]
        say(f"  {fel.ref}: figure {f.get('number') or '(no number)'}, box {f.get('box')} ({f.get('box_how')}), caption {f.get('caption')!r}, "
            f"{len(labs)} labels ({sum(1 for r in labs if r.get('box'))} with a box){'' if new else ' — a new reading of an existing figure'}")
    if notes:
        say(f"  the reader notes: {notes}")
    if words.load_words(slug, page) is None:
        say(f"  no word boxes on this page yet: dig-a ocr {slug} {page}, then dig-a pin {slug}/p{page} places every block and line on the scan")
    else:
        for e in [el] + [f for f, _, _ in res["figures"]]:
            if e.state()["base"]:
                side = lines.write(e, by)
                c = side["counts"]
                say(f"  {e.ref}: placed {c['placed']} of {c['rows']} rows on the scan (words {c['token']}, the reading's box {c['reading']}, "
                    f"layout {c['layout']}, ink {c['ink']}; unplaced {c['unplaced']}), {c['lines']} printed lines")
    say(f"next: dig-a show {el.ref} · dig-a figures {slug}/p{page} · dig-a refs {slug}/p{page}")


def _text_elements(ref: Ref, kinds=("text", "figure")) -> list[Element]:
    from . import viewer
    out = []
    for log in viewer._logs(ref.slug):
        el = viewer._element(ref.slug, log)
        if (ref.page and el.ref.page != ref.page) or (ref.element and el.ref.element != ref.element):
            continue
        st = el.state()
        if st.get("base") and not st.get("retired") and st["kind"] in kinds:
            out.append(el)
    return out


def _read_contents(el: Element, reader: str, box, hint, by: str, adopt: str | None = None):
    """R71: a contents page, list of tables or index read line by line with roles and levels (contents.py). A new reading of an element
    that exists is kept beside the base (its lines are not compared cell by cell with a plain reading) until adopted."""
    import time
    from . import contents as C
    t0 = time.time()
    cols, rows, method, notes = C.read(reader, el.ref.slug, el.ref.page, box, hint)
    existed = el.exists()
    lost = []
    if existed:                     # a printed column the base holds and this reading does not: adopting would lose it (faithful.md)
        C0 = C._cols(el.state())
        names = {c["id"] for c in cols} | {(c.get("name") or "").strip().lower() for c in cols}
        lost = [c["id"] for c in el.state()["columns"] if c["id"] not in C0 and c["id"] not in names and (c.get("name") or "").strip().lower() not in names]
    rd = el.add_reading("table", cols, rows, method, by, box=box, notes=notes)
    if existed and adopt:
        if lost:
            raise FolioError(f"{el.ref}: the base has the printed column{'s' if len(lost) > 1 else ''} {', '.join(lost)}, which this reading does not: not adopted "
                             f"(reading {rd['id']} kept beside it). Read again with a --hint naming the column, then adopt")
        el.adopt(rd["id"], adopt, by)
    say(f"{el.ref}: read as contents by {method['reader']} ({method.get('model')}), {len(rows)} lines ("
        + ", ".join(f"{n} {r}" for r, n in sorted(method["roles"].items(), key=lambda x: -x[1])) + "); entries: "
        + (", ".join(f"{n} {lv}" for lv, n in sorted(method["levels"].items(), key=lambda x: -x[1])) or "none")
        + f"; {time.time() - t0:.0f} s; reading {rd['id']}")
    if el.state()["base"] != rd["id"]:
        say(f"  kept beside the base {el.state()['base']}: dig-a adopt {el.ref} {rd['id']} --reason … (or reread … --contents --adopt REASON)")
    if lost:
        say(f"  the base has the printed column{'s' if len(lost) > 1 else ''} {', '.join(lost)}, which this reading does not: do not adopt it as it is "
            f"(read again with a --hint naming the column)")
    if notes:
        say(f"  the reader notes: {notes}")
    say(f"  its entries, links and the link check: dig-a contents {el.ref}")


def cmd_contents(a):
    """R71: contents pages, lists of tables and indexes. A book: its contents elements and whether they are understood. An element: its
    lines with role and level, each printed page number as the pdf page and element it names, and the link check (read-only).
    REF/ROW --as ROLE [--level LEVEL]: record what a line is ('-' takes the record back)."""
    from . import contents as C
    ref = Ref.parse(a.ref)
    if ref.row:
        if not a.role:
            raise FolioError("say what the line is: --as entry --level table (dig-a contents -h)")
        el = Element(Ref(ref.slug, ref.page, ref.element)).must_exist()
        role = None if a.role == "-" else a.role
        C.set_line(el, ref.row, role, a.level, lib.who(a.by), a.reason)
        say(f"{el.ref}/{ref.row}: " + (f"recorded as {role}{' (' + a.level + ')' if a.level else ''}" if role else "back to what the reading says"))
        return
    if not ref.element:
        b = C.book(ref.slug)
        els = [e for e in b["elements"] if not ref.page or e["page"] == ref.page]
        if a.json:
            print(json.dumps({"elements": els, "skimmed": b["skimmed"]}, ensure_ascii=False, indent=1))
            return
        for e in els:
            say(f"{e['ref']}  {e['kind']}  {e['rows']} lines, " + (f"{e['entries']} entries" if e["structured"] else
                "read as a plain table: no roles, levels or links (dig-a reread REF --contents)"))
        if not els:
            say(f"no contents or index element in {ref.slug}" + (f" on pdf {ref.page}" if ref.page else ""))
        if b["skimmed"] and not ref.page:
            say(f"pages a glance called contents or index with no such element: pdf {', '.join(map(str, b['skimmed']))}")
        return
    el = Element(ref).must_exist()
    st = el.state()
    v = C.view(el, st)
    if a.json:
        print(json.dumps(v, ensure_ascii=False, indent=1))
        return
    c = v["counts"]
    say(f"# {el.ref}@{st['version']}  {v['kind']}  {c['rows']} lines, {c['entries']} entries"
        + (" (" + ", ".join(f"{n} {lv}" for lv, n in c["levels"].items()) + ")" if c["levels"] else ""))
    if not v["structured"]:
        say("  read as a plain table: no line has a role or level (dig-a reread REF --contents, or dig-a contents REF/ROW --as …)")
    for e in v["entries"]:
        if a.open and not (e["role"] == "entry" and any(not x["element"] and x["why"] for x in e.get("links") or [])):
            continue
        ind = "  " * e.get("depth", 0)
        what = e.get("level") or e["role"] or "?"
        text = " ".join(x for x in (e["label"], e["title"]) if x)
        line = f"{e['row']}  {what:<12} {ind}{text}" + (f"  … {e['page']}" if e["page"] else "")
        for x in e.get("links") or []:
            if x["element"]:
                line += f"  -> {x['element']}"
            elif x["pdf"]:
                line += f"  -> pdf {x['pdf']} ({x['how']}; {x['why']})"
            else:
                line += f"  -> ? ({x['why']})"
        say(line)
    say(f"links: {c['pages_named']} page numbers, {c['to_page']} placed on a pdf page ({c['seen']} seen there), {c['to_element']} to the "
        f"element they name, {c['unlinked']} not placed")
    for p in v["problems"]:
        say(f"  CHECK {p['row']}: {p['what']}")


def cmd_block(a):
    """The agent's word on the page's build: which part a block is, and which group it stands in. It stands over what a reading gave."""
    ref = Ref.parse(a.ref)
    el = Element(ref).must_exist()
    if not ref.row and not a.add:
        raise FolioError("give the block: dig-a block SLUG/pN/ELEMENT/bNNN --part t05 | --in \"left column\"; or add one the reading did "
                         "not give: dig-a block SLUG/pN/ELEMENT --add --after bNNN --part footnotes/r002")
    what = {}
    if a.part is not None:
        if a.part == "-":
            what["part"] = None
        else:
            from . import blocks as _Bp
            pname, prows = _Bp.part_spec(a.part)
            other = Element(Ref(ref.slug, ref.page, pname)).must_exist()
            if prows:
                have = list(other.state()["rows"])
                pname, prows = _Bp.part_spec(a.part, {pname: have})
                bad = [r for r in prows if r not in have]
                if bad:
                    raise FolioError(f"{other.ref} has no row {', '.join(bad)} (rows: {', '.join(have[:8])}…)")
            what["part"] = str(other.ref)
            what["part_rows"] = prows or None
    if a.into is not None:
        what["path"] = [] if a.into == "-" else [g.strip() for g in a.into.split(">") if g.strip()]
    if a.add:
        if not what.get("part") and not a.text:
            raise FolioError("a block you add is a part of the page (--part NAME[/ROWS]) or text the page prints that nothing holds (--text \"…\" --as ROLE)")
        after_ = a.after or ref.row
        if "path" not in what and after_:       # a block put after another stands where that one stands, unless said otherwise
            try:
                from . import paras as _Pp
                prev = next((b_ for b_ in _Pp.blocks(el, el.state()) if after_ in b_["rows"]), None)
                if prev and prev.get("path"):
                    what["path"] = [g["label"] for g in prev["path"]]
            except Exception:          # noqa: BLE001
                pass
        ev = el.add_block(lib.who(a.by), after_, a.reason, **what, role=a.role, text=a.text)
        if getattr(a, "box", None):
            _block_box(el, ev["row"], a)
        say(f"{el.ref}: block {ev['row']} added " + (f"after {ev['after']}" if ev.get("after") else "first")
            + (f": it is {what['part']}" + (f" ({', '.join(what['part_rows'])})" if what.get("part_rows") else "") if what.get("part") else "")
            + (f", in {' > '.join(what['path'])}" if what.get("path") else ""))
        return
    if not what and getattr(a, "box", None):
        _block_box(el, ref.row, a)
        return
    if not what:
        raise FolioError("say what: --part ELEMENT (the table or figure this block is; '-' none) and/or --in \"group > group\" ('-' none), or --box")
    if getattr(a, "box", None):
        _block_box(el, ref.row, a)
    rows = list(el.state()["rows"])
    run = rows[rows.index(ref.row):rows.index(a.through) + 1] if a.through and ref.row in rows and a.through in rows else [ref.row]
    for r in run:
        el.set_block(r, lib.who(a.by), a.reason, **what)
    say(f"{el.ref}: {len(run)} block{'s' if len(run) > 1 else ''}: " + "; ".join(
        ([f"is {what['part'] or 'no recorded part'}"] if "part" in what else []) +
        ([f"stands in {' > '.join(what['path']) or 'no group (across the page)'}"] if "path" in what else [])))


def _say_build_asks(el):
    """R78: once a blocks reading is the page's build, what it now asks, all at once (the unit's list says the same): the text element is
    new work (a name, an item, its boxes looked at), blocks that stand on the same print, lines the print sets apart inside a paragraph."""
    from . import blocks as _B, items as _I, paras as _P
    try:
        st = el.state()
        asks = []
        if not st.get("name"):
            asks.append(f"a name (dig-a name {el.ref} --ours \"…\")")
        if not _I.part_of(el) and not _I.row_parts(el):
            asks.append(f"its item (dig-a part {el.ref} --of mNNN --as ROLE)")
        asks.append(f"its boxes looked at once pinned (dig-a pin {el.ref.slug}/p{el.ref.page}; dig-a view {el.ref} --cells; dig-a pin {el.ref} --reviewed \"…\")")
        bl = _P.blocks(el, st)
        if len(bl) >= 4 and not any(b.get("path") for b in bl):
            asks.append(f"its groups, or that it is one run (dig-a block {el.ref}/bNNN --in \"…\" --through bNNN)")
        for x in _B.place_faults(el, st, bl)[:6]:
            asks.append(f"{x['a']} and {x['b']} stand on the same print ({round(100 * x['share'])}%): one is placed on the other's")
        for x in _P.lines_set_apart(el, st, bl)[:6]:
            asks.append(f"{x['block']} holds a line the print sets apart ({x['row']} '{x['text'][:30]}'): a heading or display of its own?")
        say(f"  the page's build now asks (also on the unit's list): " + "; ".join(asks))
    except Exception as e:          # noqa: BLE001  (a fact that cannot be computed here is said at hand-in)
        say(f"  (what the build asks could not be listed here: {e})")


def _block_box(el, row, a):
    """A block's place given by hand (Fao c047): the hand box of its text cell, as `dig-a pin TEXT/bNNN/text --box` records it."""
    b = [float(v) for v in a.box]
    if not (0 <= b[0] < b[2] <= 1000 and 0 <= b[1] < b[3] <= 1000):
        raise FolioError(f"box {b}: x0 y0 x1 y1 in permille of the page, x0 < x1 and y0 < y1")
    st = el.state()
    col = st["columns"][-1]["id"] if st["columns"] else "text"
    pin.set_agent_box(el, row, col, b, lib.who(a.by), src="block")
    say(f"{el.ref}/{row}: boxed at {b} (look: dig-a view {el.ref} --cells; then dig-a pin {el.ref} --reviewed \"…\")")


def cmd_witness(a):
    """Lay the page's other machine readings beside a part: where they read a figure otherwise. Prints; stores and refuses nothing."""
    from . import witness
    from .element import all_elements
    ref = Ref.parse(a.ref).need("page")
    els = [Element(ref)] if ref.element else [e for e in all_elements(ref.slug, pages={ref.page})]
    n = 0
    for el in els:
        st = el.must_exist().state() if ref.element else el.state()
        if st.get("retired") or not st.get("base"):
            continue
        try:
            from . import items as _I
            if _I.rough_layer(el, st):
                continue                # the rough layer is itself one of the witnesses
        except Exception:          # noqa: BLE001
            pass
        got = witness.compare(el, st)
        if not got["witnesses"]:
            say(f"{el.ref}: no other reading of this page to compare with (no OCR words, no text layer): dig-a ocr {ref.slug} {ref.page}")
            return
        ds = got["differences"]
        say(f"{el.ref}: {got['units']} " + ("blocks" if st["kind"] == "text" else "cells") + f" beside {', '.join(got['witnesses'])}: "
            f"{len({(d['row'], d['col']) for d in ds})} where a witness reads a figure otherwise"
            + (f"; {got['not_compared']} with no place on the scan, not compared" if got["not_compared"] else ""))
        for d in ds[: None if a.all else 40]:
            n += 1
            say(f"  {d['row']}/{d['col']}  {d['witness']}"
                + (f"  does not read {', '.join(d['lacks'])}" if d["lacks"] else "")
                + (f"  reads also {', '.join(d['extra'])}" if d["extra"] else "")
                + f"\n      here: {d['text'][:110]!r}\n      it:   {d['reads'][:110]!r}")
        if len(ds) > 40 and not a.all:
            say(f"  … {len(ds) - 40} more (--all)")
    say("A witness is a machine with slips of its own. A difference is a place to look at the print (dig-a view REF/ROW), not an error "
        "and not a correction; agreement is not proof either." if n else "No difference in figures. That is not proof: two machines can share a slip.")


def cmd_blank(a):
    """A page with nothing printed, said once (blank.py): checked against its OCR words and the parts on it, or refused. Hand-in takes
    such a page as complete with no element. Without --seen or --withdraw: the statements recorded for the book, and whether each holds."""
    from . import blank
    ref = Ref.parse(a.ref)
    slug = ref.slug
    if a.seen is None and a.withdraw is None:
        got = blank.statements(slug)
        for p, e in sorted(got.items()):
            if ref.page and p != ref.page:
                continue
            why = blank.why_not(slug, p)
            say(f"pdf {p}  by {e.get('by')}  seen: {e.get('seen')}" + (f"  NO LONGER HOLDS: {why}" if why else ""))
        if ref.page and ref.page not in got:
            why = blank.why_not(slug, ref.page)
            say(f"pdf {ref.page}: no blank statement; " + (f"it may not be said: {why}" if why else "it may be said (dig-a blank REF --seen \"…\")"))
        say(f"{len(got)} blank pages said in {slug}")
        return
    if not ref.page or ref.element:
        raise FolioError("name the page: BOOK/pN")
    by = lib.who(a.by)
    if a.withdraw is not None:
        blank.withdraw(slug, ref.page, a.withdraw, by)
        say(f"withdrawn: pdf {ref.page} is no longer said to be blank")
        return
    blank.say(slug, ref.page, a.seen, by)
    say(f"pdf {ref.page} of {slug} recorded as blank (nothing printed): hand-in takes it as complete with no element")


def cmd_looked(a):
    """Answer an item of a unit's list that asks: looked, and the page is right as it stands (looked.py). Without --item: the answers
    recorded for the book or the place."""
    from . import harness as H, looked, refresh as R
    ref = Ref.parse(a.ref)
    slug, where = ref.slug, str(ref)
    if not a.item:
        got = [(k, v) for k, v in looked.answers(slug).items() if not ref.page or k[0] == where or k[0].startswith(f"{slug}/p{ref.page}/")]
        for (w, k), v in sorted(got):
            say(f"{w}  {k}  by {v.get('by')}  seen: {v.get('seen')}  because: {v.get('because')}")
        say(f"{len(got)} answers recorded" + ("" if got else f" for {where}"))
        return
    by = lib.who(a.by)
    if a.withdraw:
        looked.withdraw(slug, where, a.item, by, a.because or "")
        say(f"withdrawn: {a.item} on {where} is asked again")
        return
    if not (a.seen and a.because):
        raise FolioError("say what you saw and why it stays: --seen \"what is printed there\" --because \"why the page is right as it is\"")
    if not ref.page:
        raise FolioError("name the place the item names (its `where`): BOOK/pN or BOOK/pN/PART")
    _, units, _ = H.state(slug)
    hit = None
    for uid, u in units.items():
        if u["unit"].get("kind") == "plan" or ref.page not in set(u["unit"].get("pages") or []):
            continue
        for it in R.checklist(slug, u["unit"])["items"]:
            if it["where"] != where:
                continue
            if it.get("key") == a.item:
                hit = it
            elif a.item in (it.get("keys") or {}):      # an item listing several facts, each answered on its own (a page's unheld lines)
                hit = {**it, "what": it["keys"][a.item]}
    if not hit:
        raise FolioError(f"no item {a.item} on {where} asks now (dig-a harness refresh-list {slug} UNIT prints the list; only an item whose "
                         "fix names `dig-a looked` can be answered this way)")
    held_by, not_print = [x.strip() for x in a.held_by or [] if x.strip()], (a.not_print or "").strip()     # one unit per flag: a header cell's id has commas
    if hit.get("answer_needs"):      # the answer claims a fact dig-a can check: it says which, and what can be checked is
        _looked_claim(slug, ref.page, a.item, held_by, not_print)
    elif held_by or not_print:
        raise FolioError(f"{a.item} asks no --held-by or --not-print: answer it with --seen and --because")
    if a.item.startswith("head-row-"):      # R78: "the print repeats the line" is a claim about where the row is printed: checked
        from . import items as _It
        el_ = Element(Ref.parse(where))
        st_ = el_.state()
        on = [(r, p) for r in hit.get("cells") or [] if r in st_["rows"] for p in [_It.head_row_place(el_, st_, r)] if p and p["where"] == "head"]
        if on:
            raise FolioError(f"{a.item}: " + "; ".join(f"{r} is printed at y≈{p['row_y'][0]}-{p['row_y'][1]}‰, {p['why']} (the head's lowest line "
                             f"at y≈{p['head_y'][0]}-{p['head_y'][1]}‰)" for r, p in on) + ". A row that stands on the head is the head typed "
                             "again, not a line the print repeats. Record in the header what the row has and it lacks (a stub column's head: "
                             f"dig-a header {where} …), then drop the row (dig-a drop {where}/ROW --seen … --reason …). If the row's boxes are "
                             f"wrong and the line is printed again lower down, box it there (dig-a pin {where}/ROW/COL --box …) and answer again.")
    looked.add(slug, where, a.item, a.seen, a.because, by, what=hit["what"][:300], held_by=held_by, not_print=not_print)
    say(f"recorded: {where} {a.item} stays ({a.because}); it is asked again only if the fact changes")


def _looked_claim(slug, page, key, held_by, not_print):
    """A printed line no part holds is answered with a claim dig-a can check: the units that hold it (they must spell it, together), or
    that it is no print. Anything else is refused, with the line as the OCR has it and what each named unit says."""
    from . import coverage
    if bool(held_by) == bool(not_print):
        raise FolioError("say what the line is: --held-by PART/ROW[/COL] (one or more, the units that together spell it; dig-a checks), or "
                         "--not-print \"what it is\" (show-through, a stain, an OCR invention). A unit cut short is completed, not answered.")
    if not_print:
        return
    r = coverage.page(slug, page)
    u = next((x for x in r.get("unheld") or [] if x.get("key") == key), None)
    if u is None:
        raise FolioError(f"{key}: no such line on pdf {page} now (dig-a coverage {slug}/p{page})")
    got = coverage.spelled_by(slug, page, u["text"], held_by)
    if got["ok"]:
        if got.get("misread"):          # accepted only through the OCR's known misreadings of figures: said, so the agent sees which
            say(f"{key}: {got['why']}")
        return
    lines = [f"{key}: {got['why']}.", f"  the line as the OCR reads it (y≈{u['y']}‰): {u['text']}"]
    lines += [f"  {uid.split('/', 2)[-1]}: {text[:200]}" for uid, text in got["units"]]
    lines += ["  Either: complete the unit's text where it is cut short (a correction with --seen what is printed), and the line is held;",
              "  or name the units that do spell it (--held-by, in reading order);",
              "  or, if the line is no print at all, --not-print \"what it is\"."]
    raise FolioError("\n".join(lines))


def cmd_see(a):
    """Ask the vision model anything about a page or a region of it; the answer is printed, nothing is stored. A tool for an agent to
    reason about a page (how is it built? is this a table or a list? which lines belong together?) before deciding how to read it."""
    ref = Ref.parse(a.ref).need("page")
    prompt = ("Look at this image of a printed page (or a region of one) and answer the question. Return only JSON: "
              '{"answer": your answer (a string, or a JSON structure if the question asks for one)}.\n\nQuestion: ' + a.ask)
    got, method = readers.ask_page(a.reader or "vlm", ref.slug, ref.page, prompt, _box(a), None)
    lib.append_jsonl(lib.source_dir(ref.slug) / "asks.jsonl", lambda ex: {      # what was spent, for dig-a cost; never book content
        "at": lib.now(), "by": lib.who(getattr(a, "by", None)), "pdf_page": ref.page, "box": _box(a), "ask": a.ask[:300],
        "model": method.get("model"), "usage": method.get("usage") or {}})
    ans = got.get("answer", got)
    print(ans if isinstance(ans, str) else json.dumps(ans, ensure_ascii=False, indent=1))
    say(f"  (asked {method.get('model')}; nothing stored)")


def cmd_figures(a):
    """R56: the figures of a book or page: number, caption, box, what it shows, its lettering and where each label is on the scan.
    On one figure, --shows / --number / --caption set them (an agent's words, recorded under its name)."""
    from . import blocks, lines
    ref = Ref.parse(a.ref)
    if ref.element and (a.shows or a.number or a.caption):
        el = Element(ref).must_exist()
        if el.state()["kind"] != "figure":
            raise FolioError(f"{el.ref} is a {el.state()['kind']}, not a figure")
        el._append("figure", lib.who(a.by), **{k: v for k, v in (("shows", a.shows), ("number", a.number), ("caption", a.caption)) if v})
        say(f"{el.ref}: recorded")
    els = _text_elements(ref, ("figure",))
    if not els:
        say(f"no figure at {ref} (dig-a read {ref.slug}/pN --as text --blocks reads a page's figures)")
        return
    for el in els:
        st = el.state()
        f = blocks.figure_view(el, st, {r: (b or {}).get("box") or st["boxes"].get(r) for r, b in lines.view(el, st)["blocks"].items()})
        labs = f["labels"]
        say(f"{el.ref}  Fig. {f['number'] or '?'}  box {f['box']} ({f['box_how']})  caption {f['caption']!r}")
        if f["shows"]:
            say(f"    shows ({'the vision model' if f['shows_src'] == 'model' else f['shows_by'] or f['shows_src']}): {f['shows']}")
        if labs:
            say(f"    lettering, {sum(1 for x in labs if x['box'])} of {len(labs)} placed: " + "  ".join(f"{x['text']}{'' if x['box'] else ' (unplaced)'}" for x in labs))


def cmd_refs(a):
    """R56, R69: printed references (a footnote mark, "See notes at end of table", "(continued)", "see Table 12", Eq. (3), Fig. 41,
    Art. 62, a key printed once for a section) of a book, page, unit or element, each with its target or why it has none (read-only).
    REF[/ROW[/COL]] --add --kind KIND --to|--place|--external|--none …: record one by hand; --withdraw xN: take one back."""
    from . import blocks, harness as H, printrefs
    ref = Ref.parse(a.ref)
    if getattr(a, "unexplained", False):      # the book's open questions about its marks: one line a mark, not one a figure
        us = printrefs.book_unexplained(ref.slug)
        for u in us:
            say(f"{u['what']}: {u['n']} figures in {u['tables']} table{'s' if u['tables'] != 1 else ''}; "
                + ("looked for, not in this copy" if u["state"] == "not-found" else "nobody has looked yet")
                + (f": {u['why']}" if u.get("why") and u["state"] == "not-found" else "") + f"  (first: {u['first']})")
        gaps = printrefs.scan_gaps(ref.slug)
        if gaps:
            say("the scan lacks printed pages: " + "; ".join(gaps[:4]))
        from . import cite
        un = cite.unreached_notes(ref.slug, pages=[ref.page] if ref.page else None)
        if un:          # the other way round: a printed note no mark leads to (a mark not read as one, or a note for another page)
            say(f"{len(un)} printed notes no mark leads to (a key read as no mark, a mark typed into a label or kept as a note, a note "
                f"whose table is elsewhere; a note keyed by a word is not counted):")
            for n in un:
                t = n["text"] if re.match(rf"\(?{re.escape(n['mark'])}\)", n["text"] or "") else f"({n['mark']}) {n['text']}"
                say(f"  {n['ref'].split('/', 1)[1]}/{n['row']} {t[:90]}")
        if not us:
            say(f"{ref.slug}: every mark and way of printing figures has its explanation, or the book prints none"
                + (f" (but {len(un)} printed notes are reached by no mark: above)" if un else ""))
        return
    if a.add or a.withdraw:
        ref.need("page", "element")
        el = Element(Ref(ref.slug, ref.page, ref.element)).must_exist()
        by = lib.who(a.by)
        if a.withdraw:
            if not a.why:
                raise FolioError("--withdraw xN --why \"…\"")
            printrefs.withdraw(el, int(str(a.withdraw).lstrip("x")), a.why, by)
            say(f"{el.ref}: reference {a.withdraw} withdrawn (kept in the log)")
            return
        if not a.kind:
            raise FolioError(f"--kind: one of {', '.join(printrefs.KINDS)}")
        t = printrefs.parse_target(el.ref, a.to, a.place, a.external, a.none, a.looked, a.box)
        if a.none in ("not-printed", "not-found"):       # R69: the note may be printed anywhere in the book: say so only of a book searched whole
            have, n, missing = printrefs.searchable(el.ref.slug)
            if a.none == "not-printed" and missing:
                raise FolioError(f"--none not-printed: only {have} of the book's {n} pages can be searched (no word boxes on pdf {printrefs._runs(missing)[:160]}), "
                                 f"so nobody can say the note is printed nowhere. A key of marks is often printed once, in the explanatory notes at the "
                                 f"front or the back: `dig-a find {el.ref.slug} \"PATTERN\" --whole` reads the pages nobody could search with the local OCR "
                                 f"(once, no model tokens) and searches the whole book; found: extract it as a small element on its page and link it (--to pN/ELEMENT). Still not found after that: "
                                 f"--none not-printed. Pages missing from the scan: --none not-found --looked \"which printed pages the scan lacks\"")
            gaps = printrefs.scan_gaps(el.ref.slug)
            if a.none == "not-printed" and gaps:
                raise FolioError("--none not-printed: the scan does not hold the whole book (" + "; ".join(gaps[:3]) + "), and a key of marks is often "
                                 "on such pages (explanatory notes). Say what is true: --none not-found --looked \"searched all scanned pages; the scan "
                                 "lacks printed pages A-B\"")
            t["searched"] = {"pages": have, "of": n}
        ev = printrefs.record(el, a.kind, t, by, row=ref.row, col=ref.col, mark=a.mark, key=a.key, text=a.printed, why=a.why)
        tv = printrefs.target_view(t)
        say(f"{el.ref}{'/' + ref.row if ref.row else ''}{'/' + ref.col if ref.col else ''}: {a.kind} reference x{ev['n']} -> {tv['label']}")
        if t["type"] == "element" and not tv.get("exists") and lib.Ref.parse(t["ref"]).page != el.ref.page:
            say(f"  not extracted yet: make it on its page (dig-a import / read {t['ref']} …, then name, pin, part of the item). This unit may "
                "work that element although the page is not its own; hand-in holds it to the same checks as the unit's own elements.")
        return
    pages = None
    if a.unit:
        u = next((u for u in H.load(ref.slug)["unit"] if u["id"] == a.unit), None)
        if not u:
            raise FolioError(f"{ref.slug} has no unit {a.unit}")
        pages = set(u["pages"])
    elif ref.page is not None:
        pages = {ref.page}
    els = [e for e in all_elements(ref.slug, pages=pages) if not ref.element or e.ref.element == ref.element]
    if a.unit:
        els += printrefs.outside_elements(ref.slug, pages)
    n_eq = n_ref = n_ok = 0
    counts: dict = {}
    for el in els:
        st = el.state()
        if not st.get("base"):
            continue
        if st["kind"] == "text":
            for e in blocks.text_view(el, st, None)["equations"]:
                n_eq += 1
                if pages is not None and not a.open:
                    say(f"{el.ref}/{e['row']}  equation {e['label']}" + (f"  (Art. {e['article']})" if e.get("article") else "") + f"  {e['latex'][:70]}")
        for r in printrefs.references(el, st):
            if ref.row and r.get("row") != ref.row:
                continue
            n_ref += 1
            ok = r["status"] in printrefs.OK
            n_ok += ok
            counts[(r["kind"], r["status"])] = counts.get((r["kind"], r["status"]), 0) + 1
            if (pages is not None or a.list) and not (a.open and ok):
                say(printrefs.say_ref(el, r))
    if pages is None:
        for (k, st_), n in sorted(counts.items()):
            say(f"  {k:12s} {st_:10s} {n:6d}")
    say(f"{n_eq} numbered equations, {n_ref} references ({n_ok} resolved, {n_ref - n_ok} not)")


def _reread(el: Element, reader: str, hint, by: str, adopt_reason=None, box=None, numbered=False, rotate=0, trial=False, answers=None):
    st = el.must_exist().state()
    box = box or el.reading(st["base"]).get("box")
    cols, rows, method, notes = readers.read(reader, el.ref.slug, el.ref.page, st["kind"], box, hint, rotate=rotate)
    if numbered:
        number_columns(cols, rows, method)
    rd = el.add_reading(st["kind"], cols, rows, method, by, box=box, notes=notes)
    _warn_shape(cols, rows, method)
    say(f"{el.ref}: new reading {rd['id']} by {method['reader']} ({method.get('model')}), {len(rows)} rows x {len(cols)} columns")
    say(f"  box {box or 'whole page'} (permille of the page; see it: dig-a view {el.ref.slug}/p{el.ref.page} --box … or --grid)")
    if notes:
        say(f"  the reader notes: {notes}")
    if adopt_reason:
        _compare(el, rd, by)            # R115 (judge c355): the differing cells are doubted, as with reread then adopt
        if callable(answers):           # the reading is kept; its adoption names what it answers (R115)
            answers = answers(rd["id"])
        el.adopt(rd["id"], adopt_reason, by, answers=answers)
        say(f"  adopted as the base: now v{el.version()}")
    else:
        _compare(el, rd, by, trial=trial)


def cmd_reread(a):
    hint = "\n".join(h for h in ((Path(a.hint_file).read_text().strip() if a.hint_file else None), a.hint, _labels_hint(a.labels_from)) if h) or None
    if getattr(a, "blocks", False):
        ref = Ref.parse(a.ref).need("page")
        el = Element(Ref(ref.slug, ref.page, ref.element or "text"))
        box = _box(a) or (el.reading(el.state()["base"]).get("box") if el.exists() else None)
        if box is None and el.exists() and el.ref.element != "text":
            # dig-a does not guess where a part with no region is printed: the agent says it (--box), or reads the page whole.
            raise FolioError(f"{el.ref} has no region recorded, and dig-a will not guess one. Yours to choose: give the region you see "
                             f"(--box X0 Y0 X1 Y1, permille; dig-a view {ref.slug}/p{ref.page} to look) and it is read there, or read the "
                             f"page whole (dig-a read {ref.slug}/p{ref.page} --as text --blocks) and retire the parts it then holds")
        return _read_blocks(ref.slug, ref.page, el.ref.element, a.reader, box, hint, lib.who(a.by), adopt=a.adopt, no_tables=a.no_tables)
    if getattr(a, "contents", False):
        el = Element(Ref.parse(a.ref)).must_exist()
        box = _box(a) or el.reading(el.state()["base"]).get("box")
        return _read_contents(el, a.reader, box, hint, lib.who(a.by), adopt=a.adopt)
    el_ = Element(Ref.parse(a.ref))
    answers = (lambda rid: _answers(a, el_, "dig-a reread --adopt", rid)) if a.adopt else None
    if getattr(a, "bands", None):
        return _reread_bands(el_, a.reader, hint, lib.who(a.by), a.adopt, _box(a), a.bands, a.overlap, trial=a.trial, answers=answers)
    _reread(el_, a.reader, hint, lib.who(a.by), a.adopt, _box(a), numbered=a.number_columns, rotate=a.rotate, trial=a.trial, answers=answers)


def _reread_bands(el: Element, reader: str, hint, by: str, adopt_reason, box, n: int, overlap: int, trial=False, answers=None):
    """R115/R112: the same reader on strips of N printed lines, stitched into one reading kept beside the others (compared as
    any reread; --adopt makes it the base). The strips' boxes, the seams and how alike the shared lines were are in its method."""
    from . import bands
    st = el.must_exist().state()
    if st["kind"] != "table":
        raise FolioError(f"{el.ref} is not a table: --bands reads tables")
    box = box or slips.table_box(el, st)
    names = [c.get("name") or c["id"] for c in st["columns"]]
    cols, rows, method, notes = bands.read(reader, el.ref.slug, el.ref.page, box, names, n, overlap, hint)
    rd = el.add_reading("table", cols, rows, method, by, box=box, notes=notes)
    _warn_shape(cols, rows, method)
    b = method["bands"]
    say(f"{el.ref}: new reading {rd['id']} by {method['reader']} ({method.get('model')}) in {len(b['strips'])} strips of {n} lines, "
        f"{len(rows)} rows x {len(cols)} columns")
    for s in b["seams"]:
        if s.get("skipped") or not s.get("shared") or s.get("label_conflicts"):
            say(f"  seam before strip {s['strip']}: " + (s.get("skipped") or f"{s.get('shared', 0)} lines shared (of {overlap}), "
                f"{s.get('label_conflicts', 0)} with other labels" + (" — asked again" if s.get("retried") else "")))
    found = slips.find(el, slips.as_table(rd), pdf.page_words(el.ref.slug, el.ref.page), numfmt.of(el.ref.slug), box, others=False)
    say(f"  slips in the new reading: {len(found)}" + "".join(f"\n    {slips.text(st, r)}" for r in found))
    if adopt_reason:
        _compare(el, rd, by)            # R115 (judge c355): the differing cells are doubted, as with reread then adopt
        if callable(answers):           # the reading is kept; its adoption names what it answers (R115)
            answers = answers(rd["id"])
        el.adopt(rd["id"], adopt_reason, by, answers=answers)
        say(f"  adopted as the base: now v{el.version()}")
    else:
        _compare(el, rd, by, trial=trial)


def _rows_span(st: dict, spec: str) -> list[str]:
    ids = list(st["rows"])
    lo, _, hi = spec.replace("..", ":").partition(":")
    if lo not in st["rows"] or (hi and hi not in st["rows"]):
        raise FolioError(f"--rows {spec}: give rA..rB of this table's rows")
    return ids[ids.index(lo):ids.index(hi or lo) + 1]


def cmd_slips(a):
    """R115: slipped lines, found on the page with their evidence (read-only); an agent's diagnosis recorded as fields; the fix
    by moving the reader's figures back as the doubt says."""
    el = Element(Ref.parse(a.ref)).must_exist()
    st = el.state()
    fmt = numfmt.of(el.ref.slug)
    if a.move:
        return _slips_move(el, st, a.move, lib.who(a.by), a.crop, a.sum)
    if a.diagnose:
        return _diagnose(el, st, a, fmt)
    words = pdf.page_words(el.ref.slug, el.ref.page)
    if words is None and not lib.source(el.ref.slug)["text_layer"]:
        pdf.ocr_run(el.ref.slug, [el.ref.page])
        words = pdf.page_words(el.ref.slug, el.ref.page)
    if a.reading:
        rd = el.reading(a.reading)
        table_ = slips.as_table(rd)
        runs = slips.find(el, table_, words, fmt, rd.get("box") or slips.table_box(el, st), others=False, every=a.all)
    else:
        table_ = st
        runs = slips.find(el, st, words, fmt, slips.table_box(el, st), every=a.all)
    if a.json:
        say(json.dumps([dict(slips.detail(r), raised=r["raised"]) for r in runs], ensure_ascii=False, indent=1))
        return
    say(f"{el.ref}" + (f" reading {a.reading}" if a.reading else "") + f": {len(runs)} runs of slipped figures")
    for r in runs:
        say(("  " if r["raised"] else "  (weak) ") + slips.text(table_, r))
        for p in r["page"][:12]:
            say(f"    {p['row']}/{p['col']}: table {p['table']}, printed on the line of {p['printed_on']}"
                + (f"; this line prints {p['page_here']}" + (f" = the table's {p['table_from']}" if p.get("moved") else "") if p.get("page_here") else ""))
    if not runs:
        say("  none found (the page's rough layer says where each figure is printed; a page it cannot place says nothing: look with dig-a view)")


def _diagnose(el: Element, st: dict, a, fmt):
    """R115: what an agent judged wrong in a reading, recorded as fields dig-a checks, before acting on it (slips.diagnosis)."""
    rows = _rows_span(st, a.rows) if a.rows else []
    cols = [c.strip() for c in (a.cols or "").split(",") if c.strip()]
    if a.kind not in ("lost-column",):           # a column the reading lost has no id: its printed name is said
        bad = [c for c in cols if c not in {x["id"] for x in st["columns"]}]
        if bad:
            raise FolioError(f"--cols: {el.ref} has no column {', '.join(bad)}")
    det = slips.diagnosis(el, st, a.kind, rows, cols, a.shift, fmt, issue=a.from_issue, crop=a.crop, relation=a.sum,
                          reading=a.from_reading, seen=facts.short(a.seen, "--seen"))
    says, why, _ = slips.KINDS[a.kind]
    where = (f"lines {rows[0]}..{rows[-1]}" if rows else "") + (f" ({', '.join(cols)})" if cols else "")
    text = f"diagnosis {a.kind}: {where.strip()}: {says.replace('--shift', format(a.shift or 0, '+d'))}; checked: " + "; ".join(det["checked"])
    found_by = "agent:slip" if a.kind in ("shift", "merged", "split-line", "lost") else "agent:diagnosis"
    iss = el.issue(rows[0] if rows else None, None, text[:300], lib.who(a.by), found_by=found_by, detail=det, why=[why])
    say(f"raised {iss['id']} on {el.ref}: {text}" if iss else "that diagnosis is already open")
    if iss:
        say(f"  answer it: " + (f"dig-a slips {el.ref} --move {iss['id']} (the figures moved), " if a.kind == "shift" else "") +
            f"dig-a reread {el.ref} --bands 12 --adopt … --answers {iss['id']}, or dig-a adopt {el.ref} RID --answers {iss['id']}")


def cmd_diagnose(a):
    el = Element(Ref.parse(a.ref)).must_exist()
    return _diagnose(el, el.state(), a, numfmt.of(el.ref.slug))


def _slips_move(el: Element, st: dict, iid: str, by: str, crop: str | None = None, relation: str | None = None):
    iss = st["issues"].get(iid)
    if not iss or not iss.get("open") or not str(iss.get("found_by")).endswith(":slip"):
        raise FolioError(f"{el.ref} has no open slip doubt {iid} (dig-a slips {el.ref}; dig-a check raises them as check:slip)")
    det = iss.get("detail") or {}
    if det.get("page"):
        todo = slips.moves(st, det)
    else:           # an agent's diagnosis: each figure of the lines goes `shift` lines on, where the print has it
        if det.get("kind", "shift") != "shift":
            raise FolioError(f"{iid} is a diagnosis of {det.get('kind')} lines: nothing to move; reread the lines (dig-a reread {el.ref} --bands 12 "
                             f"or dig-a crossread) and adopt with --answers {iid}")
        ids, k = list(st["rows"]), int(det["shift"])
        todo = []
        for r in det["rows"]:
            i = ids.index(r) + k
            for c in det["cols"]:
                if 0 <= i < len(ids) and (st["rows"][r].get(c) or "") != (st["rows"][ids[i]].get(c) or ""):
                    todo.append((ids[i], c, st["rows"][ids[i]].get(c) or "", st["rows"][r].get(c) or "", r))
        # the values are taken before any is written: a figure moved out of a line that also receives one is the old one
    if not todo:
        raise FolioError(f"{iid}: nothing to move (no line of the run where the page confirms the figure; fix by rereading in bands)")
    # the print is checked before figures move (judge 59b1): an agent's diagnosis brings the evidence it was checked with; a check's
    # doubt needs a crop naming a figure on a line of the run, or a sum that closes only once moved
    ev = det.get("evidence") or {}
    seen = ({k: ev[k] for k in ("crop", "sum", "reading") if ev.get(k)} if not (crop or relation) else {}) or slips.check_move(el, st, todo, crop, relation)
    for row, col, now, new, src in todo:
        el.correct(row, col, new, by, f"moved from {src} (slip {iid}: the reader put it {det.get('shift', 0):+d} line(s) off)", None,
                   {"basis": "slip", "issue": iid, "from": f"{src}/{col}", **seen}, now)
    left = sorted({r for r in det.get("rows", [])} - {t[0] for t in todo})
    if el.state()["issues"].get(iid, {}).get("open"):
        el.resolve(iid, "corrected", by, note=f"moved {len(todo)} figures back" + (f"; lines not confirmed: {', '.join(left[:8])}" if left else ""))
    say(f"{el.ref}: moved {len(todo)} figures as {iid} says (now v{el.version()})")
    for row, col, now, new, src in todo[:20]:
        say(f"  {row}/{col}: '{now}' -> '{new}' (from {src})")
    if left:
        say(f"  lines of the run the page does not confirm, left as they are: {', '.join(left)} — reread them on a crop (dig-a crossread)")


def cmd_import(a):
    by, el = lib.who(a.by), Element(Ref.parse(a.ref))
    notes, extras = {}, {}
    raw = Path(a.csv).read_text(encoding="utf-8-sig")
    if a.kind == "text" and (a.lines or raw.lstrip().split("\n", 1)[0].strip().lower() not in ("text", "line", "lines", "content")):
        # printed text: one line of the file is one row, no header and no '# ' needed (a headerless file; a first line 'text' is a header)
        cols, rows, notes = from_text_lines(raw)
    elif a.lines:
        if not a.columns:
            raise FolioError("--lines needs --columns \"label,col2,col3,…\" (the first is the label column)")
        src_ = lib.source(el.ref.slug)
        brk = getattr(a, "brackets", None) or src_.get("brackets") or (src_.get("facts", {}).get("brackets") or {}).get("value") or "key"
        cols, rows, notes = from_lines(Path(a.csv).read_text(encoding="utf-8"), [c.strip() for c in a.columns.split(",")], extras, brackets=brk)
    else:
        cols, rows = from_csv(Path(a.csv))
    if a.kind == "text" and len(cols) == 1 and cols[0]["name"].strip().lower() not in ("text", "line", "lines", "content"):
        # a one-column text file has no header: its first line is printed text, not a column name (FAO wave 5 lost page numbers)
        cols, rows = table(["text"], [[cols[0]["name"]]] + [[r["cells"][cols[0]["id"]]] for r in rows])
        say("  no header line ('text') found: the first line is kept as text")
    first = not el.exists()
    method = {"reader": "import", "model": None, "how": a.method, "file": Path(a.csv).name, "file_sha256": lib.sha256_file(Path(a.csv))}
    if a.kind == "table":
        # R111: figures come from the readers. A cell note `// @COL seen: TEXT` says what the agent saw printed in that cell
        from . import typed as T
        seen = {}
        for rid, col, text in list(extras.get("cell_notes", [])):
            if text.lower().startswith(T.SEEN_PREFIX):
                seen[(rid, col)] = text[len(T.SEEN_PREFIX):].strip()
                extras["cell_notes"].remove((rid, col, text))
        if seen:
            method["seen"] = {f"{r}/{c}": v for (r, c), v in seen.items()}
        sources = []
        for s in getattr(a, "from_ref", None) or []:      # a reading on another page the table is split out of, named and checked
            sel = Element(Ref.parse(s))
            if not sel.exists() or sel.ref.slug != el.ref.slug:
                raise FolioError(f"--from {s}: no such element of {el.ref.slug} (the part whose reading this table is taken from)")
            sources.append(sel)
        if sources:
            method["from"] = [str(s.ref) for s in sources]
        nf = T.new_figures(el, cols, rows, seen, sources)
        if nf and not getattr(a, "no_reader", None):
            raise FolioError(
                f"{el.ref}: {len(nf)} figures of this file are on the same line of nothing the readers read (this table's content and "
                "readings, those of the other parts of its page, and of the parts named with --from): "
                + ", ".join(f"{x['row']}/{x['col']} '{x['value']}'" for x in nf[:10]) + (f" … and {len(nf) - 10} more" if len(nf) > 10 else "")
                + ". Figures come from the readers, not from typing (R111); nothing was kept. Rebuilding the table's structure is yours and "
                "passes (a slid line moved, a merged cell split, a heading, a line of periods moved from the head, a table split out of the "
                "reading of its page or column): only figures no reader read are refused. Taken from a part on another page: --from "
                "pN/PART. A line or cell the readers missed: read it first on its crop (dig-a reread "
                f"{el.ref} --box X0 Y0 X1 Y1, kept as a reading; dig-a crossread for single cells), then import again. A figure the readers "
                "still disagree on: dig-a fix … --seen \"what is printed\", or `// @COL seen: what is printed` after its line in the file. "
                "A table no reader can read (handwriting, a drawing, a layout every reader fails on after the crops were tried): "
                "--no-reader \"why\", recorded with the reading")
        if getattr(a, "no_reader", None):
            if not nf:
                raise FolioError("--no-reader says no reader can read this table, but every figure of the file is one the readers read "
                                 "(here, on its page or in a part named with --from): import it without --no-reader")
            method["no_reader"] = a.no_reader
            say(f"  {len(nf)} figures no reader read, typed because: {a.no_reader}")
    if getattr(a, "markup", False):        # R53: cells typed with markup (docs/markup.md) keep it as `marked`; the cell holds the plain text
        from . import markup as MK
        nm = 0
        for r in rows:
            for c, v in list(r["cells"].items()):
                if v and MK.has_markup(v):
                    r.setdefault("marked", {})[c] = v.strip()
                    r["cells"][c] = MK.plain(v).strip()
                    nm += 1
        method["markup"] = MK.VERSION
        say(f"  {nm} cells typed with markup: kept as their printed formatting, the plain text as the value")
    if extras.get("keys"):
        method["footnote_keys_moved_out"] = extras["keys"]      # `20.217[2)]` in a lines file: the key set aside beside the figure
    rd = el.add_reading(a.kind, cols, rows, method, by, header=extras.get("header") or None)
    say(f"{el.ref}: kept reading {rd['id']} from {a.csv}, {len(rows)} rows x {len(cols)} columns")
    n_roles, n_spans = sum(1 for r in rows if r.get("role")), sum(len(r.get("spans") or []) for r in rows)
    if n_roles or n_spans or extras.get("header"):
        say(f"  printed structure kept with the reading: {len(extras.get('header') or [])} header cells, {n_roles} row roles, {n_spans} spans"
            + ("" if first or a.adopt else f" (they take effect when it is adopted: dig-a adopt {el.ref} latest)"))
    if extras.get("keys"):
        allk = [k for v in extras["keys"].values() for k in v.values()]
        paren = sum(1 for k in allk if re.fullmatch(r"\(\d+\)", k))
        say(f"  {len(allk)} bracketed parts [..] taken off their figures and held beside them (cell = the figure only; `show --lines` prints them back as [..]; they are not lost)"
            + (f": {paren} of the form [(n)]. If the page prints bracketed figures as data (a count), import again with --brackets value "
               "(or set \"brackets\": \"value\" in source.json): the cell then holds them as printed" if paren else ""))
    back = None
    if first:
        for rid, text in notes.items():
            el.note(rid, None, text, by)
        for rid, col, text in extras.get("cell_notes", []):
            el.note(rid, col, text, by)
        n = len(notes) + len(extras.get("cell_notes", []))
        if n:
            say(f"  {n} notes kept from the // parts of lines")
    else:
        # the element has a base: the file is kept as a reading and compared, its differing cells doubted. With --adopt as well (R115,
        # judge c355): the adoption then closes only the doubts of the cells what it answers covers; the others stay open, as when the
        # file is imported first and adopted after
        _compare(el, rd, by, imported=True)
        if notes or extras.get("cell_notes"):
            # a note goes to the row its line matches (by label); the rest are said
            from .element import match_cols, match_rows
            back = {v: k for k, v in match_rows(el.state(), rd).items()}
            cback = {v: k for k, v in match_cols(el.state(), rd).items()}      # the file's column -> the base's column (by position when the names differ)
            lost, made = [], 0
            have = {(n.get("row"), n.get("col"), str(n.get("text"))) for n in el.state()["notes"]}      # a note already in force is not made twice
            for rid, text in notes.items():
                if rid in back:
                    if (back[rid], None, text) not in have:
                        el.note(back[rid], None, text, by)
                        made += 1
                else:
                    lost.append(rid)
            for rid, col, text in extras.get("cell_notes", []):
                bcol = cback.get(col)
                if rid in back and bcol and bcol in el.state()["rows"][back[rid]]:
                    if (back[rid], bcol, text) not in have:
                        el.note(back[rid], bcol, text, by)
                        made += 1
                else:
                    lost.append(rid)
            total = len(notes) + len(extras.get("cell_notes", []))
            say(f"  {made} notes made from the // parts of lines ({total - len(lost) - made} were already in force)" + (f"; no matching row for the notes of lines {', '.join(sorted(set(lost)))}: dig-a note them" if lost else ""))
        if a.adopt:
            answers = _answers(a, el, "dig-a import --adopt", rd["id"])     # the reading stays kept beside the base when refused
            el.adopt(rd["id"], a.adopt, by, answers=answers)
            say(f"  adopted as the base: now v{el.version()} (its differences with the old base stay doubted unless what it answers covers them, R115; earlier corrections are not carried: a typed table is a fresh look"
                "; R111: a figure that differs from every vision model reading gets a doubt check:typed unless the file says what is printed there)")
            _typed_doubts(el, by)


def cmd_typed(a):
    """R111: typed figures that differ from every vision model reading: listed with what the record says of each; --crossread puts the
    readers on a crop of each unanswered one first; --flag raises the doubts at once."""
    from . import typed as T
    ref = Ref.parse(a.ref)
    if ref.element:
        els = [Element(ref).must_exist()]
    else:
        els = [e for e in all_elements(ref.slug) if ref.page is None or e.ref.page == ref.page]
    by = lib.who(a.by) if (a.crossread or a.flag) else None
    totals = {"differ": 0, "nothing": 0, "agree": 0, "look": 0, "flagged": 0}
    for el in els:
        try:
            st = el.state()
        except FolioError:
            continue
        if st.get("retired") or st["kind"] != "table":
            continue
        d = T.disagreements(el, st)
        if not d["cells"]:
            continue
        from .viewer import _checked
        chk = _checked(el, st)
        stat = {(x["row"], x["col"]): T.status(el, st, (x["row"], x["col"]), chk) for x in d["cells"]}
        none = [x for x in d["cells"] if stat[(x["row"], x["col"])] == "nothing"]
        totals["differ"] += len(d["cells"])
        totals["nothing"] += len(none)
        say(f"{el.ref}: {len(d['cells'])} typed figures differ from every vision model reading ({d['compared']} cells compared, "
            f"{d['unpaired']} not paired): {sum(1 for s in stat.values() if s == 'checked')} checked, "
            f"{sum(1 for s in stat.values() if s == 'doubt')} with a doubt, {sum(1 for s in stat.values() if s == 'readers')} read alike "
            f"by the readers on a crop, {len(none)} with nothing")
        for x in (d["cells"] if a.all else none):
            say(f"  {T.say(x)}  [{stat[(x['row'], x['col'])]}]")
        if a.crossread or a.flag:
            r = T.catch_up(el, by, use_crossread=a.crossread, flag=a.flag, provider=a.reader)
            for k in ("agree", "look", "flagged"):
                totals[k] += r[k]
            if r["crossread"]:
                say(f"  the readers on a crop: {r['agree']} read the typed figure (a note says what they read: no check against the print, R108), "
                    f"{r['look']} do not settle it (a doubt check:typed with what they read, for your look)")
            elif r["flagged"]:
                say(f"  {r['flagged']} doubts raised (check:typed)")
    say(f"{totals['differ']} typed figures differ from every vision model reading, {totals['nothing']} with nothing recorded"
        + (f"; the readers on a crop: {totals['agree']} agree, {totals['look']} left for a look" if a.crossread else "")
        + (f"; {totals['flagged']} doubts raised" if a.flag and not a.crossread else ""))
    if totals["nothing"] and not (a.crossread or a.flag):
        say("  next: dig-a typed REF --crossread (the readers on a crop of each, R108)")


def cmd_compare(a):
    el = Element(Ref.parse(a.ref)).must_exist()
    rd = el.reading(a.reading)
    say(f"{el.ref}: reading {rd['id']} by {rd['method']['reader']} ({rd['method'].get('model')})")
    _compare(el, rd, lib.who(a.by), a.figures)


def cmd_readers(a):
    say("textlayer  the text embedded in the PDF (free)", "ocr        local OCR for scans: lines of text with positions (CPU)",
        f"vlm        the default vision model: vlm:{readers.default_provider()} (FOLIO_VLM_PROVIDER); vlm:NAME[:MODEL] picks another")
    for name in readers.providers():
        _n, c = readers.provider_cfg(name)
        has = readers._key_of(c) is not None
        say(f"  vlm:{name:10} {'available' if has else 'no key    '}  {c['api']:9} model {c['model']} (family {readers.family(c) or '?'}) at {c['url']}"
            + (f" — {c['note']}" if c.get("note") else ""))
    for name, c in readers.configured().items():
        gone = readers.missing(c)
        say(f"{name:10} {'not installed here (' + gone + ' is not there)' if gone else 'available'}  {c.get('model', name)} "
            f"(family {c.get('family', '?')})" + (", takes turns on a shared device" if c.get("lock") and not gone else "")
            + (f" — {c['note']}" if c.get("note") and not gone else ""))
    fams = {readers.family(readers.provider_cfg(n)[1]) for n in readers.providers() if readers._key_of(readers.provider_cfg(n)[1]) is not None}
    fams |= {c.get("family") for c in readers.configured().values() if not readers.missing(c)}
    fams.discard(None)
    if len(fams) < 2:
        say(f"only {len(fams)} model famil{'y' if len(fams) == 1 else 'ies'} can read here ({', '.join(sorted(fams)) or 'none'}): a second, independent reading "
            "needs a key for another provider (docs/readers.md, \"Without a GPU\")")


DASHES = "-\u2010\u2011\u2012\u2013\u2014\u2015\u2212_"      # a printed dash, however the reader drew it (French p118: '_' vs '-' counted as 13-19% wrong)


def _same(a: str, b: str, fmt=None) -> bool:
    from .element import _norm
    na, nb = checks.number(a, fmt), checks.number(b, fmt)
    if a.strip() and b.strip() and set(a.strip()) <= set(DASHES) and set(b.strip()) <= set(DASHES):
        return True
    return (na is not None and na == nb) or "".join(a.split()).lower() == "".join(b.split()).lower() or (
        na is None and nb is None and _norm(a) == _norm(b) != "")


def _vote(el: Element, by: str) -> tuple[int, int, int]:
    """Settle disagreements between readings where a clear majority exists.

    For each cell two readings disagree on, every kept reading is asked. If
    more than half of at least three say the same, that value is taken: the
    doubt is closed if it is already the content, or the cell is corrected,
    marked as decided by vote, with no claim that anyone looked at the page.
    Readings by one model family share their habits, so a vote is weaker than
    a look; it is recorded as what it is."""
    stood = changed = left = 0
    F = numfmt.of(el.ref.slug)
    for iss in el.open_issues():
        if not iss["found_by"].startswith("disagreement:") or not iss.get("row") or not iss.get("col"):
            continue
        st = el.state()
        vals = el.readings_of_cell(iss["row"], iss["col"], st)
        current = st["rows"][iss["row"]][iss["col"]]
        groups: list[list[str]] = []
        for v in vals.values():
            for g in groups:
                if _same(g[0], v, F):
                    g.append(v)
                    break
            else:
                groups.append([v])
        groups.sort(key=len, reverse=True)
        top = groups[0] if groups else []
        if len(groups) == 1 and len(vals) >= 2:      # the readings only differed in marks, accents or spacing
            el.resolve(iss["id"], "not a difference", by, note="the readings say the same apart from footnote keys, accents or spacing")
            stood += 1
            continue
        if (iss["row"], iss["col"]) in st["corrected"] and iss.get("value") != current:
            # the cell was corrected after this doubt was raised: the doubt was about a value that is gone
            el.resolve(iss["id"], "corrected", by, note="the cell has been corrected since")
            stood += 1
            continue
        if len(vals) < 3 or len(top) * 2 <= len(vals) or (iss["row"], iss["col"]) in st["corrected"]:
            left += 1
            continue
        tally = f"{len(top)} of {len(vals)} readings ({', '.join(f'{k}={v!r}' for k, v in vals.items())})"
        if _same(top[0], current, F):
            el.resolve(iss["id"], "agreed by vote", by, note=tally)
            stood += 1
        else:
            el.correct(iss["row"], iss["col"], top[0], by, f"vote: {tally}", None, {"basis": "vote", "readings": vals}, current)
            changed += 1
    return stood, changed, left


def cmd_readings(a):
    """Every kept reading of an element, side by side for a run of rows: what an agent needs to see which one slid."""
    from .element import match_rows
    ref = Ref.parse(a.ref)
    el = Element(ref).must_exist()
    st = el.state()
    ids = list(st["rows"])
    lo, _, hi = (a.rows or f"{ids[0]}:{ids[-1]}").partition(":")
    span = ids[ids.index(lo):ids.index(hi or lo) + 1]
    seen = []
    for e in el.events():
        if e["event"] == "reading" and e["reading"] not in seen:
            seen.append(e["reading"])
    say(f"# {el.ref}@{st['version']}  the content, then each reading's rows matched to it ('·' = same as the content)")
    cols = [c["id"] for c in st["columns"]]
    width = [max(len(st["rows"][r].get(c, "")) for r in span) for c in cols]
    for r in span:
        say(f"{r}  " + "  ".join(st["rows"][r].get(c, "")[:26].ljust(min(w, 26)) if i == 0 else st["rows"][r].get(c, "").rjust(w) for i, (c, w) in enumerate(zip(cols, width))))
    for rid in seen:
        rd = el.reading(rid)
        tag = " (the base)" if rid == st["base"] else (f" (retired: {el.retired_readings()[rid]})" if rid in el.retired_readings() else "")
        say(f"## {rid}{tag}: {len(rd['rows'])} rows x {len(rd['columns'])} columns")
        if len(rd["columns"]) != len(cols):
            say("   laid out differently: not comparable column by column")
            continue
        rowmap = match_rows(st, rd) if rid != st["base"] else {r: r for r in ids}
        theirs = {x["id"]: list(x["cells"].values()) for x in rd["rows"]}
        for r in span:
            if r not in rowmap:
                say(f"{r}  (no matching row)")
                continue
            vals = theirs[rowmap[r]]
            say(f"{r}  " + "  ".join((v[:26].ljust(min(w, 26)) if i == 0 else ("·" if _same(v, st["rows"][r].get(c, "")) else v).rjust(w))
                                     for i, (v, c, w) in enumerate(zip(vals, cols, width))))


def cmd_recompare(a):
    """Compare every kept reading that has the content's columns with the content again, then vote."""
    el, by = Element(Ref.parse(a.ref)).must_exist(), lib.who(a.by)
    st = el.state()
    # a reading someone replaced by adopting another was judged worse: comparing with it again only re-raises
    # the doubts the adopt closed (FAO wave 4-5: 90 such per replaced page)
    seen = [e["replaces"] for e in el.events() if e["event"] == "adopt" and e.get("replaces")]
    if seen:
        say(f"{el.ref}: not compared again (replaced by an adopt): {', '.join(dict.fromkeys(seen))}")
    for e in el.events():
        if e["event"] == "reading" and e["reading"] not in seen and e["reading"] != st["base"] and e["reading"] not in el.retired_readings():
            seen.append(e["reading"])
            rd = el.reading(e["reading"])
            if len(rd["columns"]) == len(st["columns"]):
                say(f"{el.ref}: reading {rd['id']}")
                _compare(el, rd, by)
    stood, changed, left = _vote(el, by)
    say(f"vote: {stood} doubts closed, {changed} cells changed to the majority, {left} left open")


def cmd_vote(a):
    el = Element(Ref.parse(a.ref)).must_exist()
    stood, changed, left = _vote(el, lib.who(a.by))
    say(f"{el.ref}: {stood} doubts closed (the content was the majority), {changed} cells changed to the majority, {left} left open "
        f"(fewer than three readings, no majority, or someone already corrected the cell)")


def cmd_batch(a):
    """Read a run of pages the same way, unattended. Per page: readings until
    two agree on the table's shape (columns, lines with figures); the content
    is built on one of those; the others of that shape are compared with it
    cell by cell; where they disagree another reading is taken and the
    majority decides. What no majority settles stays open for someone to look
    at. Pages already done are skipped, so a run can be stopped and resumed."""
    import collections
    from concurrent.futures import ThreadPoolExecutor
    s, by = lib.source(a.source), lib.who(a.by)
    slug = s["slug"]
    hint = "\n".join(h for h in ((Path(a.hint_file).read_text().strip() if a.hint_file else None), a.hint) if h)
    pages = [p for p in range(a.first, a.last + 1) if 1 <= p <= s["pdf_pages"]]
    most = a.readings + a.extra

    def shape(rd):
        return (len(rd["columns"]), sum(1 for r in rd["rows"] if any(any(ch.isdigit() for ch in (r["cells"].get(c["id"]) or "")) for c in rd["columns"][1:])))

    def one(page):
        el = Element(Ref(slug, page, a.name))
        extra = a.hint_even if page % 2 == 0 else a.hint_odd
        facing = None
        if a.labels_from_facing and page % 2 == 1 and Element(Ref(slug, page - 1, a.name)).exists():
            facing = _labels_hint(f"{slug}/p{page - 1}/{a.name}")
        page_hint = "\n".join(x for x in (hint, extra, facing) if x).strip() or None

        def kept():
            ids = []
            for e in (el.events() if el.exists() else []):
                if e["event"] == "reading" and e["reading"] not in ids:
                    ids.append(e["reading"])
            return [el.reading(i) for i in ids]

        def take():
            err = None
            for _ in range(3):      # a model answer that cannot be parsed is asked for again
                try:
                    cols, rows, method, notes = readers.read(a.reader, slug, page, "table", None, page_hint)
                    break
                except FolioError as e:
                    err = e
            else:
                raise err
            if a.number_columns:
                number_columns(cols, rows, method, name_label=True)
            return el.add_reading("table", cols, rows, method, by, notes=notes)
        try:
            while len(kept()) < a.readings:
                take()
            while True:
                rds = kept()
                top, k = collections.Counter(shape(r) for r in rds).most_common(1)[0]
                if k >= min(2, a.readings) or len(rds) >= most:
                    break
                take()
            if k < min(2, a.readings):
                el.issue(None, None, f"no two of {len(rds)} readings agree on the shape of this table "
                         f"({', '.join(f'{c} columns x {r} lines' for c, r in map(shape, rds))}): it needs a region, a better hint, or a person",
                         by, found_by="batch:shape")
                return page, f"NO AGREEMENT on shape after {len(rds)} readings"
            st = el.state()
            if shape(el.reading(st["base"])) != top:
                el.adopt(next(r["id"] for r in rds if shape(r) == top), f"{k} of {len(rds)} readings have this shape ({top[0]} columns, {top[1]} lines with figures)", by)

            def compare_all():
                base = el.state()["base"]
                for r in kept():
                    if shape(r) == top and r["id"] != base:
                        _quiet(_compare, el, r, by)
            compare_all()
            disputed = lambda: [i for i in el.open_issues() if i["found_by"].startswith("disagreement:")]
            while disputed() and sum(shape(r) == top for r in kept()) < 3 and len(kept()) < most:
                take()
                compare_all()
            stood, changed, left = _vote(el, by)
            _quiet(cmd_check, argparse.Namespace(ref=str(el.ref), by=by))
            rds = kept()
            return page, (f"{top[0]} columns x {top[1]} lines, {len(rds)} readings ({sum(shape(r) == top for r in rds)} of that shape); "
                          f"vote: {stood} stood, {changed} changed; {len(el.open_issues())} open")
        except Exception as e:      # one bad page must not stop the run
            return page, f"FAILED: {type(e).__name__}: {str(e)[:160]}"
    with ThreadPoolExecutor(a.parallel) as pool:
        for page, line in pool.map(one, pages):
            print(f"{slug}/p{page}/{a.name}: {line}", flush=True)
    _remind_to_measure(slug, by)


def _remind_to_measure(slug, by=None):
    """Every run ends by saying what earlier runs measured and what experiments are open, so the
    next choice is made from evidence and an open question is not forgotten. The figures are those of
    the pages this agent read first (`by`); with none settled yet, the source's own, said to be everyone's."""
    import io, contextlib

    def summary(first_by):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_quality(argparse.Namespace(source=slug, element=None, first_by=first_by))
        return [l for l in buf.getvalue().splitlines() if l and not l.startswith(slug) and "judged" not in l and "left out of the figure" not in l]
    mine = summary(by) if by else []
    lines = [l for l in mine if "elements," in l]
    if lines:
        print(f"measured so far on the pages YOU read first ({by}; share of first-reading cells that had to be repaired):", flush=True)
        for l in mine:
            print("  " + l, flush=True)
    else:
        allp = summary(None)
        if allp:
            print(f"measured so far on this source, ALL agents' pages together (none of the pages {by or 'you'} read first is settled yet; dig-a quality {slug} --first-by NAME for one agent):", flush=True)
            for l in allp:
                print("  " + l, flush=True)
    exp = lib.source_dir(slug) / "method" / "experiments.toml"
    if exp.exists():
        import tomllib
        open_ones = [k for k, v in tomllib.loads(exp.read_text()).items()
                     if isinstance(v, dict) and not v.get("result") and not any(isinstance(x, dict) and x.get("result") for x in v.values())]
        if open_ones:
            print(f"open experiments in {exp}: {', '.join(open_ones)}", flush=True)
    print("if this run went worse than the figures above, find out why before reading more (docs/method.md)", flush=True)


def _quiet(fn, *args):
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args)


def _answers(a, el: Element, what: str, rid: str | None = None):
    """R115: what a replacement of a table's reading, or a pass over many of its cells, answers (--answers): a diagnosis or a doubt
    with fields, checked (slips.answered); refused without one. An adoption that changes no cell of the table (a structure
    backfill, notes, heads: 1,654 past adoptions surveyed, docs/readers.md) is not asked."""
    if not el.exists():
        return None
    st = el.state()
    if st["kind"] != "table" or not st.get("base"):
        return None
    ids = [x.strip() for x in (getattr(a, "answers", None) or "").split(",") if x.strip()]
    if rid and not ids:
        d = differences(st, el.reading(rid), numfmt.of(el.ref.slug))
        if not (d["diffs"] or d["only_other"] or d["only_current"]):
            return None
    slips.answered(el, st, ids, what, rid)
    return ids or None


def cmd_adopt(a):
    el = Element(Ref.parse(a.ref)).must_exist()
    answers = None
    if a.reading == "latest":      # the reading kept last (an import just made), so nobody has to copy its id
        a.reading = [e["reading"] for e in el.events() if e["event"] == "reading"][-1]
        lr, base = el.reading(a.reading), el.reading(el.state()["base"])
        say(f"latest reading: {a.reading} by {lr['method']['reader']} ({lr['method'].get('model')}), made {lr.get('made')}; current base {base['id']} made {base.get('made')}")
        if a.reading == base["id"] or str(lr.get("made")) < str(base.get("made")):
            raise FolioError(f"the latest reading {a.reading} is not newer than the current base {base['id']}: nothing to adopt (import first, then adopt latest)")
    old = el.reading(el.state()["base"])["method"].get("footnote_keys_moved_out") or {}
    new_keys = el.reading(a.reading)["method"].get("footnote_keys_moved_out") or {}
    if old and not new_keys:
        say(f"warning: the current base set aside {sum(len(v) for v in old.values())} footnote keys and {a.reading} holds none; "
            f"they stay in the old reading only. Record them as cell notes (dig-a note) or keep them in the cells of your CSV.")
    carry = True if a.carry else (False if a.fresh else None)
    answers = _answers(a, el, "dig-a adopt", a.reading)
    ev = el.adopt(a.reading, a.reason, lib.who(a.by), carry, answers=answers)
    try:        # the page's reading now stands: the tables it sees that no part holds become parts
        from . import blocks as _Bk
        if _Bk.is_blocks_reading(el.reading(a.reading)) and not getattr(a, "no_tables", False):
            _Bk.make_tables(el, el.reading(a.reading)["method"].get("reader_spec") or "vlm", lib.who(a.by), say)
            _say_build_asks(el)
    except FolioError:
        raise
    except Exception as e:          # noqa: BLE001
        say(f"  (tables the reading sees were not made parts: {e})")
    say(f"{el.ref}: reading {a.reading} is now the base (v{el.version()}); " + (
        "earlier corrections were carried over" if ev.get("carry", True) else
        "earlier corrections were NOT carried (a typed table is a fresh look; --carry to carry them)"))
    _typed_doubts(el, lib.who(a.by))


def _typed_doubts(el: Element, by: str) -> None:
    """R111: a typed base's figures that differ from every vision model reading say what is printed (the file's `// @COL seen: …`),
    else get a doubt `check:typed` for the readers on a crop and then the agent's eye."""
    from . import typed as T
    st = el.state()
    rd = el.reading(st["base"]) if st["base"] else None
    if st["kind"] != "table" or not rd or rd["method"].get("reader") not in T.TYPED:
        return
    seen = {tuple(k.split("/", 1)): v for k, v in (rd["method"].get("seen") or {}).items()}
    T.raise_doubts(el, by, seen, out=say)


# ---- looking -----------------------------------------------------------------

def _show(el: Element, version, as_csv: bool, row: str | None = None, a_keys_hidden: bool = False, wide: bool = False):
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

    set_aside = {} if a_keys_hidden else el.keys(st)

    def mark(r, c):
        v = st["rows"][r].get(c, "")
        if (r, c) in set_aside:
            v = f"{v}[{set_aside[(r, c)]}]"      # a key the reading set aside, printed beside this figure
        return v + ("*" if (r, c) in st["corrected"] else "") + ("?" if (r, c) in open_cells or (r, None) in open_cells else "")
    body = [[r] + [mark(r, c) for c in cols] for r in st["rows"] if row in (None, r)]
    if st["kind"] != "text" and structure.has_structure(st) and row is None:
        # the printed form: header lines with their spans, roles, full-width labels, a spanned value once across its columns
        for line in structure.render(st, {b[0]: dict(zip(cols, b[1:])) for b in body}, wide):
            say(line)
        say(f"# printed structure: {len(st['header'])} header cells, {len(st['roles'])} recorded roles, "
            f"{sum(len(v) for v in st['spans'].values())} spans (dig-a structure {el.ref}); a value centred across columns is ONE printed value")
    elif st["kind"] == "text":
        from .blocks import is_blocks_reading, build_said, build_line
        # a text read as blocks: a block that is another part of the page (▦) says its role, the part and the part's rows (c247)
        built = build_said(st, rd) if is_blocks_reading(rd) else {}
        here = f"{el.ref.slug}/p{el.ref.page}"
        for b in body:
            x = built.get(b[0])
            first, nl, rest = b[1].partition("\n")      # on the block's first line: a table typed whole runs on for many lines
            tail = (f"  → {build_line(x, here)}" if x["part"] else "  → table: no part of the page holds it yet (dig-a block REF/ROW --part …)"
                    if x["role"] == "table" else "") if x else ""
            say(f"{b[0]}  {first}{tail}{nl}{rest}")
        if any(x["part"] or x["role"] == "table" for x in built.values()):
            say(f"# → a block that is another part of the page: its role, the part (and the part's rows) and the groups it stands in "
                f"(change them: dig-a block {el.ref}/ROW --part …, --in …; dig-a role)")
    else:
        grid = [["row"] + cols] + body
        cut = 10_000 if wide else 28       # --wide: nothing is cut (French pays-75-78: labels of 28 characters could not be told apart)
        widths = [min(cut, max(len(g[i]) for g in grid)) for i in range(len(cols) + 1)]
        for g in grid:
            say("  ".join(v[:cut].ljust(w) if i < 2 else v[:cut].rjust(w) for i, (v, w) in enumerate(zip(g, widths))).rstrip())
        if not wide and any(len(g[i]) > cut for g in grid for i in range(len(cols) + 1)):
            say(f"# cells longer than {cut} characters are cut here: dig-a show REF --wide, --csv or --lines print them whole")
    n_open = sum(i["open"] for i in st["issues"].values())
    if st["corrected"] or n_open:
        say(f"# * corrected ({len(st['corrected'])})   ? open issue ({n_open}; dig-a issues {el.ref.slug})")
    if set_aside:
        say(f"# [k)] after a figure: a footnote key printed beside it, set aside from the cell by the reading {rd['id']} "
            f"({len(set_aside)}; keyed by the reading's rows, so check them after rows were moved)")
    if rd.get("notes"):
        say(f"# reader's notes: {rd['notes']}")


def _show_reading(el: Element, rid: str, wide: bool = False):
    """`show REF --reading ID`: one kept reading of the element as it was read (not the settled content), to compare readings before
    adopting one (the hint after a blocks read). A blocks reading: each block with its role, and the part of the page it is (c247)."""
    from .blocks import is_blocks_reading, build_line
    el.must_exist()
    st = el.state()
    known = [e["reading"] for e in el.events() if e["event"] == "reading"]
    if rid not in known:
        raise FolioError(f"{el.ref} has no reading '{rid}' (its readings: {', '.join(dict.fromkeys(known)) or 'none'}; dig-a readings {el.ref})")
    rd = el.reading(rid)
    retired = el.retired_readings()
    tag = "the base" if rid == st["base"] else (f"retired: {retired[rid]}" if rid in retired else "kept beside the base " + str(st["base"]))
    m = rd.get("method") or {}
    say(f"# {el.ref} reading {rid} ({tag})  read by {m.get('reader')}{'/' + m['model'] if m.get('model') else ''}"
        f"{', made ' + str(rd['made']) if rd.get('made') else ''}: {len(rd.get('rows') or [])} rows x {len(rd.get('columns') or [])} columns")
    cols = [c["id"] for c in rd.get("columns") or []]
    rows = rd.get("rows") or []
    if is_blocks_reading(rd):
        here = f"{el.ref.slug}/p{el.ref.page}"
        for r in rows:
            text = " | ".join(str(v or "") for v in (r.get("cells") or {}).values()).replace("\n", " / ")
            x = {"role": r.get("role") or ("table" if r.get("part") else "paragraph"), "part": r.get("part"),
                 "part_rows": r.get("part_rows") if r.get("part") else None,
                 "path": r.get("path") or ([{"label": f"column {r['column']}"}] if r.get("column") else None)}
            say(f"{r['id']}  {text if wide else text[:100]}  → {build_line(x, here)}")
        say("# → each block's role as read, the part of the page it is (and the part's rows), the groups it stands in")
    else:
        cut = 10_000 if wide else 28
        grid = [["row"] + cols] + [[str(r.get("id"))] + [str((r.get("cells") or {}).get(c) or "") for c in cols] for r in rows]
        widths = [min(cut, max(len(g[i]) for g in grid)) for i in range(len(cols) + 1)]
        for g in grid:
            say("  ".join(v[:cut].ljust(w) if i < 2 else v[:cut].rjust(w) for i, (v, w) in enumerate(zip(g, widths))).rstrip())
    if rd.get("notes"):
        say(f"# reader's notes: {rd['notes']}")
    if rid != st["base"]:
        say(f"# adopt it: dig-a adopt {el.ref} {rid} --reason …; row by row against the content: dig-a readings {el.ref}")


def cmd_show(a):
    ref = Ref.parse(a.ref)
    if getattr(a, "reading", None):
        if a.lines or a.csv:
            raise FolioError("--reading prints one reading as it was read; --lines and --csv print the element's content")
        return _show_reading(Element(ref).must_exist(), a.reading, a.wide)
    if a.lines:         # the content in the `import --lines` format, to edit and import instead of typing a table again
        from . import marks as MK
        el = Element(ref).must_exist()
        st = el.state(ref.version)
        cols = [c["id"] for c in st["columns"]]
        keys = el.keys(st)
        print(f"columns: {','.join(cols)}   (import with: dig-a import REF FILE --lines --columns \"{','.join(cols)}\")", file=sys.stderr)
        by_row: dict = {}
        for n in st["notes"]:
            by_row.setdefault(n.get("row"), []).append(n)
        for h in sorted(st["header"], key=lambda h: (h["levels"][0], cols.index(h["cols"][0]) if h["cols"][0] in cols else 0)):
            say(structure.format_header_line(h))
        for rid, cells in st["rows"].items():
            # a footnote key the reading set aside comes back as `figure[key]` (an empty cell `_[key]`), which import --lines sets
            # aside again; a cell whose own text ends in what reads as a key is closed with `[]`; a newline is written `\\n` (marks.for_lines)
            vals = [MK.for_lines(cells.get(c) or "", keys.get((rid, c))).replace("\n", "\\n") for c in cols]
            tail = "".join(" // " + (f"@{n['col']} " if n.get("col") else "") + str(n.get("text") or "").replace("\n", " ") for n in by_row.get(rid, []))
            role = st["roles"].get(rid)
            if (st["kind"] == "text" or len(cols) == 1) and not any(vals[1:]) and vals[0]:
                say(f"# {vals[0]}{tail}")
                continue
            if role and role.get("wide") and role["role"] in structure.HEADING and not any(vals[1:]):
                # a heading line only where one is recorded: a row of blanks or dots the reader left empty is not one (Mulhall c029)
                say(f"#{'{' + role['role'] + '} ' if role['role'] != 'section' else ' '}{vals[0]}{tail}")
                continue
            prefix = ("{" + role["role"] + (" wide" if role.get("wide") else "") + "} ") if role else ""
            spans = {sp["cols"][0]: sp for sp in st["spans"].get(rid, [])}
            out, i = [], 1
            while i < len(cols):
                sp = spans.get(cols[i])
                if sp:
                    v = vals[cols.index(sp["anchor"])] or "_"
                    out.append(v + structure.format_span_suffix(sp))
                    i += len(sp["cols"])
                else:
                    out.append(vals[i] or "_")
                    i += 1
            lab = vals[0] + (structure.format_span_suffix(spans[cols[0]]) if cols[0] in spans else "")
            say(prefix + " | ".join([lab] + out) + tail)
        return
    _show(Element(ref), ref.version, a.csv, ref.row, a.no_keys, a.wide)


def _any_box(el: Element):
    """The region an element was read from, taken from its base reading or any other reading of it (a typed import has none)."""
    for e in reversed(el.events()):
        if e["event"] == "reading":
            b = el.reading(e["reading"]).get("box")
            if b:
                return b
    return None


_PLACED: dict = {}


def _rows_placed(el: Element, st: dict) -> dict:
    key = (str(el.ref), st["version"], st["base"])
    if key not in _PLACED:
        _PLACED[key] = _rows_placed_now(el, st)
    return _PLACED[key]


def _rows_placed_now(el: Element, st: dict) -> dict:
    label_col = st["columns"][0]["id"]
    rows = [(r, label_of(st["columns"], c, numfmt.of(el.ref.slug)), {k: v for k, v in c.items() if k != label_col}) for r, c in st["rows"].items()]
    return pdf.place_rows(el.ref.slug, el.ref.page, rows, el.reading(st["base"]).get("box") or _any_box(el))


def _where_head(el: Element, st: dict, key: str | None) -> dict | None:
    """Where a cell of the printed head (`REF/header/KEY`, KEY as pin and the unit's list name it) is printed: its own pinned box, or,
    when it has none, the table's head band (the hull of the head's pinned boxes; with none, the read region above the first row).
    `head`: the cell, `head_own`: whether the box is the cell's own (it was taken for a body row: KeyError 'header', c241)."""
    side = pin.load(el, st)
    fresh = side if side and not side.get("stale") else None
    cells = pin.head_cells(el, st, side)
    if key is None:
        hc = None
    elif key in cells:
        hc = cells[key]
    else:
        pad = lambda b, px, py: [max(0, b[0] - px), max(0, b[1] - py), min(1000, b[2] + px), min(1000, b[3] + py)]
        same = {k: h for k, h in cells.items() if k.split("@", 1)[0] == key}
        bs = [h["box"] for h in same.values() if h.get("box")] if fresh else []
        if len(same) > 1 and bs:      # 'cs_val' where 'cs_val@3' and 'cs_val@4' are printed over it: all of them shown, each named
            b = [min(x[0] for x in bs), min(x[1] for x in bs), max(x[2] for x in bs), max(x[3] for x in bs)]
            return {"box": pad(b, 3, 3), "how": f"the {len(same)} head cells over '{key}' together ("
                    + ", ".join(f"header/{k} '{str(h.get('text') or '')[:20]}'" for k, h in same.items()) + "): name one to see its own box"}
        raise FolioError(pin.header_refused(el, st, key, side) or f"{el.ref} has no header cell '{key}'")
    pad = lambda b, px, py: [max(0, b[0] - px), max(0, b[1] - py), min(1000, b[2] + px), min(1000, b[3] + py)]
    if hc and hc.get("box") and fresh:
        how = "a hand box" if hc.get("how") == "agent" else f"traced: {hc.get('how') or 'pin'}"
        return {"box": pad(hc["box"], 3, 3), "how": f"pinned: this head cell's own box ({how}) (dig-a pin)", "head": hc, "head_own": True,
                "cell_box": list(hc["box"])}
    bs = [h["box"] for h in (fresh or {}).get("header") or [] if h.get("box")]
    tail = " (this head cell has no box of its own)" if hc else ""
    if bs:
        b = [min(x[0] for x in bs), min(x[1] for x in bs), max(x[2] for x in bs), max(x[3] for x in bs)]
        return {"box": pad(b, 8, 6), "how": "the table's head band: the hull of its pinned head cells" + tail, "head": hc, "head_own": False}
    region = el.reading(st["base"]).get("box") or _any_box(el)
    body = [c["box"] for c in (fresh or {}).get("cells") or [] if c.get("box")] or [b for b in (st.get("boxes") or {}).values() if b]
    if region and body:
        top = min(b[1] for b in body)
        if top > region[1]:
            return {"box": pad([region[0], region[1], region[2], top], 0, 6), "how": "the table's head band: the read region above its first row"
                    + tail + " (the head is not pinned)", "head": hc, "head_own": False}
    if region:
        return {"box": list(region), "how": "the region this element was read from: neither the head nor its rows are placed" + tail,
                "head": hc, "head_own": False}
    return None


def _where(el: Element, st: dict, row: str | None, col: str | None) -> dict | None:
    """Where on the page a row or cell is printed, as well as can be told."""
    if row == "header" and "header" not in st["rows"]:       # a cell of the printed head, not a body row
        return _where_head(el, st, col)
    side = pin.load(el, st)
    if side and not side["stale"]:       # pinned: the cells' own boxes say where it is printed (the read box can be a draft's)
        mine = [c for c in side["cells"] if (not row or c["row"] == row) and (not col or c["col"] == col) and c.get("how") in pin.BOXED]
        own = bool(mine)
        if not mine and row:
            mine = [c for c in side["cells"] if c["row"] == row]
        if mine:
            b = [min(c["box"][0] for c in mine), min(c["box"][1] for c in mine), max(c["box"][2] for c in mine), max(c["box"][3] for c in mine)]
            padx, pady = (3, 3) if col else (8, 6)
            # a cell with no box of its own is shown by its row's hull: said so, not as 'this cell's word' (mappas c022, p72)
            return {"box": [max(0, b[0] - padx), max(0, b[1] - pady), min(1000, b[2] + padx), min(1000, b[3] + pady)],
                    "how": "pinned: " + ("this cell's word" if col and own else "the hull of the " + ("row's" if row else "table's") + " cells"
                                         + (" (this cell has no box of its own)" if col else "")) + " (dig-a pin)"}
    if not row:
        box = el.reading(st["base"]).get("box")
        return {"box": box, "how": "the region this element was read from"} if box else None
    if row in st["boxes"]:
        b = st["boxes"][row]
        return {"box": [max(0, b[0] - 8), max(0, b[1] - 6), min(1000, b[2] + 8), min(1000, b[3] + 6)], "how": "the reading recorded this line's place"}
    label = label_of(st["columns"], st["rows"][row], numfmt.of(el.ref.slug))
    slug, page = el.ref.slug, el.ref.page
    if (not lib.source(slug)["text_layer"] or lib.source(slug).get("rough_layer") == "ocr") and page not in pdf.ocr_have(slug):
        try:
            pdf.ocr_run(slug, [page])     # a scan (or a junk text layer): OCR this one page so things can be placed on it
        except FolioError:
            return None
    found = pdf.locate(slug, page, st["rows"][row].get(col, "") if col else "", label) if col else None
    if found:
        return found
    placed = _rows_placed(el, st)       # the cell was not found itself: the band of its row, placed among the rows around it
    if row in placed:
        y = placed[row]["y"]
        t = pdf.rough_tilt(slug, page)
        half = max(7.0, placed[row].get("pitch", 10.0) * 0.9)
        lo, hi = sorted((y, y + t * 1000))
        region = el.reading(st["base"]).get("box") or _any_box(el)
        x0, x1 = (region[0], region[2]) if region else (0, 1000)
        return {"box": [x0, max(0, lo - half), x1, min(1000, hi + half)], "how": "rough layer: " + placed[row]["how"]}
    # the label and the value were not found in the rough layer: place the row by any figure of it that is
    for v in st["rows"][row].values():
        if checks.number(v, numfmt.of(slug)) is not None and len(v) >= 3:
            hit = pdf.locate(slug, page, v)
            if hit:
                return {"box": [0, hit["box"][1], 1000, hit["box"][3]], "how": f"rough layer: the band of '{v}', another figure of this row"}
    return None


def _print_ys(ref, box, el):
    """The positions of the printed lines as text, so a box can be chosen without seeing the image (French c020: images were lost
    from the agent's context and permille coordinates had to be guessed). For an element: each row's place; else the rough layer's lines."""
    slug, page = ref.slug, ref.page
    if (not lib.source(slug)["text_layer"] or lib.source(slug).get("rough_layer") == "ocr") and page not in pdf.ocr_have(slug):
        try:
            pdf.ocr_run(slug, [page])
        except FolioError:
            pass
    if el is not None and not ref.row:
        st = el.state()
        if st["kind"] == "table":
            placed = _rows_placed(el, st)
            say(f"# y (permille from the top of the page) of each row of {el.ref}, from the rough layer; ≈ means between its neighbours, not found itself:")
            for rid, cells in st["rows"].items():
                p = placed.get(rid)
                say(f"  {rid}  y {'≈' if p and p['how'].startswith('between') else ' '}{p['y']:6.1f}   {label_of(st['columns'], cells, numfmt.of(el.ref.slug))[:60]}" if p else f"  {rid}  y unknown   {label_of(st['columns'], cells)[:60]}")
            return
    words = pdf.page_words(slug, page)
    if not words:
        say("# no rough layer for this page (dig-a ocr SLUG PAGE); use --grid and the image")
        return
    x0, y0, x1, y1 = box or [0, 0, 1000, 1000]
    lines: dict = {}
    for w in words:
        if x0 <= (w["box"][0] + w["box"][2]) / 2 <= x1 and y0 <= (w["box"][1] + w["box"][3]) / 2 <= y1:
            lines.setdefault(w["line"], []).append(w)
    say(f"# printed lines of the region {[x0, y0, x1, y1]} by y (permille): y from-to, x from-to, text")
    for ws in sorted(lines.values(), key=lambda ws: min(w["y"] for w in ws)):
        ws.sort(key=lambda w: w["box"][0])
        say(f"  y {min(w['box'][1] for w in ws):6.1f}-{max(w['box'][3] for w in ws):6.1f}  x {ws[0]['box'][0]:6.1f}-{ws[-1]['box'][2]:6.1f}  " + " ".join(w["text"] for w in ws)[:90])


STATUS_COLOURS = {"traced": (0, 150, 60), "near": (230, 140, 0), "wider": (200, 170, 0), "differs": (220, 0, 0), "no_token": (200, 0, 160),
                  "dash": (130, 130, 130), "blank": (190, 190, 190), "text": (0, 90, 200), "agent": (0, 170, 200),
                  "ocr_noise": (120, 60, 160), "ink": (150, 90, 40)}


def _draw_overlays(out: Path, box, ref, a) -> Path:
    """Layout regions (numbered, with label and score) and/or cell boxes coloured by status, drawn on a copy of the picture."""
    from PIL import Image, ImageDraw
    img = Image.open(out).convert("RGB")
    dr = ImageDraw.Draw(img)
    b = box or [0, 0, 1000, 1000]
    px = lambda v, i: (v - b[i]) / max(1e-9, b[i + 2] - b[i]) * (img.width if i == 0 else img.height)
    bad_boxes = []

    def rect(r):
        # a stored box with its corners the wrong way round (x0>x1 or y0>y1, e.g. a header-grid step that overran the page width):
        # PIL's rectangle() refuses it outright, so it is drawn with its corners sorted and counted, not crashed on (c005)
        x0, y0, x1, y1 = px(r[0], 0), px(r[1], 1), px(r[2], 0), px(r[3], 1)
        if x1 < x0 or y1 < y0:
            bad_boxes.append(r)
        return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
    if a.layout:
        regs = words.regions(ref.slug, ref.page)
        if not regs:
            say(f"  no layout stored for this page (dig-a layout {ref.slug} {ref.page})")
        for r in regs:
            dr.rectangle(rect(r["box"]), outline=(0, 120, 255), width=3)
            dr.text((px(r["box"][0], 0) + 4, px(r["box"][1], 1) + 2), f"region:{r['n']} {r['label']} {r['score']:.2f}", fill=(0, 90, 220))
    if a.cells and ref.element:
        el = Element(ref).must_exist()
        side = pin.load(el)
        hand = pin.agent_boxes(el, el.state())
        if not side and hand:          # boxes recorded from a file or by hand, never pinned: drawn as they are
            side = {"stale": False, "cells": [{"row": r, "col": k, "box": h["box"], "how": "agent", "status": "agent"} for (r, k), h in hand.items()]}
        unplaced = 0 if side else pin.placement(el)["unplaced"]
        if side or unplaced:           # every cell said to have no box (a null box with its why): the page as drawn is what is reviewed
            pin.record_view(el)
        if not side:
            say(f"  {ref} has no boxes yet (dig-a pin, or pin --from-file)" if not unplaced else
                f"  {ref}: no cell is boxed; {unplaced} cell{'s' if unplaced > 1 else ''} said why not (a null box with its why)")
        else:
            if side["stale"]:
                say("  the pin is STALE (the element changed since): boxes may not match the cells")
            for c in side["cells"]:
                if ref.row and c["row"] != ref.row:
                    continue
                col = STATUS_COLOURS.get("agent" if c.get("how") == "agent" else c["status"], (200, 0, 160))
                dr.rectangle(rect(c["box"]), outline=col, width=1 if c["how"] == "grid" else 2)
            heads = [h for h in side.get("header") or [] if h.get("box") and h.get("cols")] if ref.row in (None, "header") else []
            if heads:              # the printed head's cells (the unit's list asks to look at them with --cells): purple, the one named thick
                st_ = el.state()
                for h in heads:
                    mine = ref.row == "header" and ref.col == pin.side_header_key(h, st_, side)
                    dr.rectangle(rect(h["box"]), outline=(150, 0, 210), width=4 if mine else 2)
                say(f"  head cells: {len(heads)} boxes drawn in purple" + (f", header/{ref.col} thick" if ref.row == "header" and ref.col else ""))
            have = {(c["row"], c["col"]) for c in side["cells"]}
            n_hand = 0
            for (r, k), h in hand.items():        # a hand box of a cell the pin holds no entry for (a text column it did not place): drawn too
                if (r, k) in have or (ref.row and r != ref.row) or not h.get("box"):
                    continue
                dr.rectangle(rect(h["box"]), outline=STATUS_COLOURS.get("agent", (0, 170, 200)), width=2)
                n_hand += 1
            if n_hand:
                say(f"  {n_hand} hand boxes of cells the pin holds no entry for are drawn too (cyan)")
            for (r, k), h in hand.items():
                if ref.row and r != ref.row:
                    continue
                for part in h.get("parts") or []:        # a text printed in pieces: each piece, inside the hull drawn above
                    dr.rectangle(rect(part), outline=(0, 90, 200), width=2)
            for l in side.get("unclaimed", {}).get("lines", []):
                for bx in l["boxes"]:
                    dr.rectangle(rect(bx), outline=(255, 0, 200), width=3)
            say("  cells: green traced, orange near, yellow wider, red differs, magenta no word (grid slot), grey dash, light grey blank, blue text, cyan hand box; thick magenta: printed, held by no cell")
    if bad_boxes:
        say(f"  {len(bad_boxes)} box{'es' if len(bad_boxes) > 1 else ''} stored with their corners the wrong way round (x0>x1 or y0>y1): "
            f"drawn with their corners sorted; the stored box itself should be fixed")
    out = out.with_name(out.stem + "_pins.png")
    img.save(out)
    return out


def _view_refs(a) -> list[str]:
    """The refs `dig-a view` is given: on the line and in --list FILE (one a line; '#' starts a comment). A ref after the first may leave
    out what it shares with the one before: `rNNN/COL` is a cell of the same element, `pN/PART/rNNN/COL` of the same book."""
    raw = list(a.ref or [])
    if getattr(a, "list", None):
        raw += [ln.split("#", 1)[0].strip() for ln in Path(a.list).read_text().splitlines()]
    raw = [r for r in (x.strip() for x in raw) if r]
    out, last = [], None
    for r in raw:
        if last and re.fullmatch(r"r\w+/[^/]+", r) and last.element:
            r = f"{last.slug}/p{last.page}/{last.element}/{r}"
        elif last and re.fullmatch(r"p\d+/.+", r):
            r = f"{last.slug}/{r}"
        last = Ref.parse(r)
        out.append(r)
    if not out:
        raise FolioError("name what to view: a page, element, row or cell (REF), several cells (REF REF …), or --list FILE")
    return out


def _cell_tile(ref: Ref, dpi: int) -> dict:
    """One cell of a contact sheet: its crop as `dig-a view REF/ROW/COL` shows it (the cell's box with room around it, framed), its
    stored value and the word the page's OCR has there."""
    el = Element(ref).must_exist()
    st = el.state()
    where = _where(el, st, ref.row, ref.col)
    value = (st["rows"].get(ref.row) or {}).get(ref.col) if ref.row and ref.col else None
    side = pin.load(el, st) if ref.row and ref.col else None
    tok = next((c.get("token") for c in (side or {}).get("cells") or [] if c["row"] == ref.row and c["col"] == ref.col), None)
    out = {"ref": str(ref), "value": value, "ocr": tok, "image": None, "how": (where or {}).get("how") or "not placed on the page"}
    if not where:
        return out
    box = list(where["box"])
    if ref.col:             # room around a cell, as dig-a view gives it (a digit at the box's edge is not cut off)
        w, h = box[2] - box[0], box[3] - box[1]
        px, py = max(8.0, 0.35 * w), max(5.0, 0.6 * h)
        box = [round(max(0, box[0] - px), 1), round(max(0, box[1] - py), 1), round(min(1000, box[2] + px), 1), round(min(1000, box[3] + py), 1)]
    img = pdf.render(lib.blob(ref.slug), ref.page, lib.cache_dir(ref.slug) / (f"p{ref.page:04d}@{dpi}_" + "-".join(str(int(v)) for v in box) + ".png"), dpi, box)
    cell = _cell_frame(el, st, ref.row, ref.col, where) if (ref.row and ref.col and "head" not in where) else None
    if cell:
        img = _frame(img, box, cell["box"], (255, 0, 160) if cell["own"] else (255, 140, 0))
    out["image"] = img
    return out


def _contact_sheet(refs: list[str], a) -> None:
    """Several cells in one image (c027, c227, c230): each crop under a label with its number, its cell, the value stored and the OCR's
    word, so a list of cells is looked at in one image, not one image a cell. Prints the image's path and the same labels as text."""
    import hashlib
    from PIL import Image, ImageDraw, ImageFont
    dpi = a.dpi or 400
    tiles = [_cell_tile(Ref.parse(r).need("page", "element"), dpi) for r in refs]
    try:
        font = ImageFont.load_default(size=14)
    except TypeError:          # an older Pillow: its one small font
        font = ImageFont.load_default()
    label = lambda i, t, whole=False: (f"{i}. {t['ref'] if whole else t['ref'].split('/', 1)[-1]}  stored {t['value']!r}  "
                                       + (f"OCR {t['ocr']!r}" if t["ocr"] is not None else "OCR: no word"))
    ims = [Image.open(t["image"]).convert("RGB") if t["image"] else None for t in tiles]
    maxw = 900
    ims = [im.resize((maxw, max(1, round(im.height * maxw / im.width)))) if im is not None and im.width > maxw else im for im in ims]
    cols = max(1, min(a.cols or 2, len(tiles)))
    lab_h = 22
    tw = max([im.width for im in ims if im is not None] + [420])
    th = max([im.height for im in ims if im is not None] + [40]) + lab_h
    rows_n = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (tw + 10), rows_n * (th + 10)), "white")
    dr = ImageDraw.Draw(sheet)
    for k, (t, im) in enumerate(zip(tiles, ims), 1):
        x0, y0 = ((k - 1) % cols) * (tw + 10), ((k - 1) // cols) * (th + 10)
        dr.text((x0 + 3, y0 + 3), label(k, t), fill=(200, 0, 0), font=font)
        if im is not None:
            sheet.paste(im, (x0, y0 + lab_h))
        else:
            dr.text((x0 + 3, y0 + lab_h + 5), f"not placed on the page ({t['how']})", fill=(90, 90, 90), font=font)
        dr.rectangle([x0, y0, x0 + tw + 4, y0 + th + 4], outline=(200, 200, 200))
    slug = Ref.parse(refs[0]).slug
    out = lib.cache_dir(slug) / f"cells_{hashlib.sha1(('|'.join(refs) + str(dpi)).encode()).hexdigest()[:12]}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    say(str(out), f"  {len(tiles)} cells at {dpi} dpi, {cols} a row; the frame is the cell's own box (magenta) or its row's (orange):")
    for k, t in enumerate(tiles, 1):
        say("  " + label(k, t, whole=True))


def _crossread_cells(a) -> list[tuple]:
    """The cells `dig-a crossread` is given: cells (REF/ROW/COL, then rNNN/COL of the same element), rows (REF/ROW: its figure
    cells), or an element with --open (its held cells and the cells of its open doubts)."""
    out = []
    for r in _view_refs(a):
        ref = Ref.parse(r).need("page", "element")
        el = Element(ref).must_exist()
        st = el.state()
        if ref.col:
            out.append((el, ref.row, ref.col))
        elif ref.row:
            if ref.row not in st["rows"]:
                raise FolioError(f"{el.ref} has no row {ref.row}")
            out += [(el, ref.row, c["id"]) for c in st["columns"] if re.search(r"\d", str(st["rows"][ref.row].get(c["id"]) or ""))]
        elif a.open:
            seen = set()
            for i in el.open_issues():
                if i.get("row") and i.get("col") and (i["row"], i["col"]) not in seen:
                    seen.add((i["row"], i["col"]))
                    out.append((el, i["row"], i["col"]))
            for rid, cells in st["rows"].items():
                for c, v in cells.items():
                    if "?" in str(v or "") and (rid, c) not in seen:
                        seen.add((rid, c))
                        out.append((el, rid, c))
        else:
            raise FolioError(f"{r}: name cells (REF/ROW/COL), a row (REF/ROW), or the element with --open (its held cells and doubts)")
    if len(out) > a.max:
        raise FolioError(f"{len(out)} cells: more than --max {a.max}; name fewer, or raise --max (each costs a vision-model call)")
    return out


def cmd_crossread(a):
    """R108: the readers, not your eye, on given cells: each cell's crop described by the vision model and read by the local OCR,
    compared with the stored value and the table's arithmetic, one verdict a cell (docs/readers.md "Asking the readers about cells")."""
    from . import crossread as X
    import time as _t
    if a.box:          # a region of a page: its text by both families
        a.ref = (a.ref or [""])[0]
        ref = Ref.parse(a.ref).need("page")
        r = X.region(ref.slug, ref.page, _box(a), provider=a.reader, ocr=not a.no_ocr)
        if a.json:
            print(json.dumps(r, ensure_ascii=False, indent=1))
            return
        v = r.get("vlm") or {}
        say(f"{'AGREE' if r['agree'] else 'LOOK '} {ref.slug}/p{ref.page} box {r['box']} ({r['sec']} s)",
            "  vlm: " + (" / ".join(v.get("lines") or []) if "lines" in v else f"failed ({v.get('error')})") + ("  (not sure)" if v.get("sure") is False else ""),
            *(f"  {en}: {t}" for en, t in (r.get("ocr") or {}).items()))
        return
    cells = _crossread_cells(a)
    if not cells:
        say("no cells to read (an element with --open and nothing held or doubted)")
        return
    t0 = _t.time()
    res = X.crossread(cells, provider=a.reader, ocr=not a.no_ocr, vlm=not a.no_vlm, parallel=a.parallel)
    sec = _t.time() - t0
    if a.json:
        print(json.dumps([{k: v for k, v in it.items() if k not in ("el",)} for it in res], ensure_ascii=False, indent=1))
        return
    for it in res:
        say(X.line(it))
    n_look = sum(1 for it in res if it["verdict"] == "look")
    calls = sum(1 for it in res if it.get("vlm"))
    say(f"{len(res)} cells: {len(res) - n_look} agree, {n_look} to look at (dig-a view CELL CELL … for one contact sheet of those); "
        f"{calls} vision-model calls, {sec:.0f} s")


def cmd_view(a):
    refs = _view_refs(a)
    if len(refs) > 1 or getattr(a, "list", None):
        return _contact_sheet(refs, a)
    a.ref = refs[0]
    ref = Ref.parse(a.ref).need("page")
    if a.ys:
        _print_ys(ref, _box(a), Element(ref).must_exist() if ref.element else None)
        if not a.grid:
            return
    where = {"box": _box(a), "how": "the box given"} if a.box else None
    if not where and ref.element:
        el = Element(ref).must_exist()
        where = _where(el, el.state(), ref.row, ref.col)
    box = where["box"] if where else None
    if box and a.pad:
        box = [max(0, box[0] - a.pad), max(0, box[1] - a.pad), min(1000, box[2] + a.pad), min(1000, box[3] + a.pad)]
    elif box and ref.col and not a.box and not (where and "head" in where and not where.get("head_own")):
        # a cell's box is its word's, fitted to the ink: a digit at the edge was cut off (c111, c112: '1 644' looked like '1 614').
        # Show it with room around it: a third of its width each side (at least 8 permille), half its height above and below.
        w, h = box[2] - box[0], box[3] - box[1]
        px, py = max(8.0, 0.35 * w), max(5.0, 0.6 * h)
        box = [round(max(0, box[0] - px), 1), round(max(0, box[1] - py), 1), round(min(1000, box[2] + px), 1), round(min(1000, box[3] + py), 1)]
    band = bool(where and "head" in where and not where.get("head_own"))     # a head cell with no box: the head band, not a word
    dpi = a.dpi or ((500 if ref.col and not a.box and not band else 300) if box else 110)      # a cell at 500 dpi: 400 still showed 1 644 as 1 614 (c112)
    name = f"p{ref.page:04d}@{dpi}" + ("_" + "-".join(str(int(v)) for v in box) if box else "") + ".png"
    out = pdf.render(lib.blob(ref.slug), ref.page, lib.cache_dir(ref.slug) / name, dpi, box)
    cell = _cell_frame(el, el.state(), ref.row, ref.col, where) if (ref.col and ref.row and box and not a.box and where) else None
    if where and where.get("head_own") and not (a.plain or a.layout or a.cells or a.grid):
        out = _frame(out, box, where["cell_box"], (255, 0, 160))       # the head cell's own box, framed as a body cell's is
    if cell and not (a.plain or a.layout or a.cells or a.grid):
        # a cell's crop shows its neighbours' lines too (mappas c019, c022, c024): the cell's own box is framed on a copy, so the
        # plain crop's cache stays as it was (--plain gives it)
        out = _frame(out, box, cell["box"], (255, 0, 160) if cell["own"] else (255, 140, 0))
    if a.layout or a.cells:
        out = _draw_overlays(out, box, ref, a)
    if a.grid:                # permille marks down the left edge and across the top, to place boxes without guessing
        from PIL import Image, ImageDraw
        img = Image.open(out).convert("RGB")
        dr = ImageDraw.Draw(img)
        b = box or [0, 0, 1000, 1000]
        for v in range(0, 1001, 50):
            if b[1] <= v <= b[3]:
                y = (v - b[1]) / max(1e-9, b[3] - b[1]) * img.height
                dr.line([(0, y), (14 if v % 100 else 28, y)], fill=(220, 0, 0), width=2)
                if v % 100 == 0:
                    dr.text((30, y - 6), str(v), fill=(220, 0, 0))
            if b[0] <= v <= b[2]:
                x = (v - b[0]) / max(1e-9, b[2] - b[0]) * img.width
                dr.line([(x, 0), (x, 14 if v % 100 else 28)], fill=(0, 0, 220), width=2)
                if v % 100 == 0:
                    dr.text((x + 3, 30), str(v), fill=(0, 0, 220))
        out = out.with_name(out.stem + "_grid.png")
        img.save(out)
    if a.rotate:              # straighten a skewed scan for looking (lines of a block then line up); the record is not touched
        from PIL import Image
        rot = Image.open(out).convert("L").rotate(a.rotate, resample=Image.BICUBIC, expand=False, fillcolor=255)
        out = out.with_name(out.stem + f"_rot{a.rotate:+.1f}.png")
        rot.save(out)
    say(str(out))
    say(f"  pdf page {ref.page}" + (f", box {box} ({where['how']})" if box else ", whole page"
        + (" (could not place this on the page; pass --box x0 y0 x1 y1 in permille to zoom)" if ref.row else "")))
    if ref.row == "header" and ref.element and not where and not a.box:
        say(f"  head cell header/{ref.col}: neither its head nor the table's rows or region are placed on the page: the whole page is shown")
    if where and "head" in where and where["head"] is not None:
        hc = where["head"]
        drawn = "" if (a.plain or a.layout or a.cells or a.grid) else " framed in magenta"
        say(f"  head cell header/{ref.col} '{str(hc.get('text') or '')[:40]}' over {', '.join(hc.get('cols') or [])}: "
            + (f"the box{drawn} is the cell's own {[round(v, 1) for v in where['cell_box']]}" if where.get("head_own")
               else "it has no pinned box of its own: the crop is the table's head band (box it: dig-a pin " + f"{ref}" + " --box X0 Y0 X1 Y1)"))
    if cell:
        drawn = "" if (a.plain or a.layout or a.cells or a.grid) else (" framed in magenta" if cell["own"] else " framed in orange")
        say(f"  cell {ref.row}/{ref.col} ({cell['where']}): settled value '{cell['value']}'; "
            + (f"the box{drawn} is the cell's own {[round(v, 1) for v in cell['box']]} ({cell['how']})" if cell["own"]
               else f"the box{drawn} is only its row's {[round(v, 1) for v in cell['box']]} ({cell['how']}): the cell itself was not placed"))


def _cell_frame(el, st, row, col, where) -> dict | None:
    """The box a cell view frames, before the view's padding: the cell's own (its pinned word, or the rough layer's word of its
    value), else only its row's (the hull of the row's pinned cells, or the row's band). With the settled value and the row's label."""
    if row not in st["rows"]:
        return None
    from .timeline import _where as said_where
    out = {"value": st["rows"][row].get(col) or "", "where": said_where(st, row, col, numfmt.of(el.ref.slug))}
    side = pin.load(el, st)
    if side and not side["stale"]:
        mine = [c for c in side["cells"] if c["row"] == row and c["col"] == col and c.get("how") in pin.BOXED]
        own = bool(mine)
        mine = mine or [c for c in side["cells"] if c["row"] == row]
        if mine:
            b = [min(c["box"][0] for c in mine), min(c["box"][1] for c in mine), max(c["box"][2] for c in mine), max(c["box"][3] for c in mine)]
            return {**out, "box": b, "own": own, "how": "pinned: " + ("this cell's word" if own else "the hull of the row's cells")}
    how = where.get("how") or ""
    if how in pdf.LOCATE_WORD:      # the rough layer found the value itself: its word, without locate's padding
        p = pdf.LOCATE_PAD
        b = where["box"]
        return {**out, "box": [b[0] + p if b[0] > 0 else 0, b[1] + p if b[1] > 0 else 0, b[2] - p if b[2] < 1000 else 1000,
                               b[3] - p if b[3] < 1000 else 1000], "own": True, "how": how}
    return {**out, "box": list(where["box"]), "own": False, "how": how}


def _frame(out: Path, crop, frame, colour) -> Path:
    """A thin frame drawn round `frame` (permille of the page) on a copy of the crop `out` (of the page's box `crop`)."""
    from PIL import Image, ImageDraw
    img = Image.open(out).convert("RGB")
    sx = img.width / max(1e-9, crop[2] - crop[0])
    sy = img.height / max(1e-9, crop[3] - crop[1])
    r = [(frame[0] - crop[0]) * sx, (frame[1] - crop[1]) * sy, (frame[2] - crop[0]) * sx, (frame[3] - crop[1]) * sy]
    r = [max(0, min(img.width - 1, r[0])), max(0, min(img.height - 1, r[1])), max(0, min(img.width - 1, r[2])), max(0, min(img.height - 1, r[3]))]
    ImageDraw.Draw(img).rectangle(r, outline=colour, width=2)
    out = out.with_name(out.stem + "_cell.png")
    img.save(out)
    return out


def cmd_sheet(a):
    s = lib.source(a.source)
    pages = list(range(a.first, min(a.last, s["pdf_pages"]) + 1, a.step))
    out = pdf.sheet(lib.blob(s["slug"]), pages, lib.cache_dir(s["slug"]) / f"sheet_{a.first}_{a.last}_{a.step}.png", a.cols, a.dpi)
    say(str(out), f"  {len(pages)} pages, pdf {pages[0]}..{pages[-1]}" + (f" every {a.step}" if a.step > 1 else "") + ", numbered in red")


def _figures_wrong(st, first, cols, split=False):
    """Figures of the settled content that the reading does not have at the same place in the same line,
    lines aligned by their figures. Labels and column positions are not compared."""
    import difflib

    def toks(cells):
        out = []
        for v in cells:
            v = re.sub(r"(?<![\d.,])\d{1,2}\)|\*", " ", str(v or ""))
            out += [re.sub(r"\D", "", t) for t in re.findall(r"\d[\d.,\u202f ]*\d|\d", v)]
        return [t for t in out if t]
    truth = [toks(st["rows"][r].get(c) for c in cols) for r in st["rows"]]
    ids = [c["id"] for c in first["columns"]][1:]
    other = [toks(r["cells"].get(c) for c in ids) for r in first["rows"]]
    a, b = ["|".join(r) for r in truth], ["|".join(r) for r in other]
    pair = [None] * len(truth)
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for k in range(i2 - i1):
                pair[i1 + k] = other[j1 + k]
        elif tag == "replace":
            for i in range(i1, i2):
                j = max(range(j1, j2), key=lambda j: difflib.SequenceMatcher(None, a[i], b[j]).ratio())
                if difflib.SequenceMatcher(None, a[i], b[j]).ratio() > 0.5:
                    pair[i] = other[j]
    if not split:
        return sum(1 for i, row in enumerate(truth) for k, d in enumerate(row) if not (pair[i] and k < len(pair[i]) and pair[i][k] == d))
    # `quality` (R26): a figure the reading's line lacks altogether (a column not read) is counted apart as dropped, as rows
    # missing are; only a figure read as another is wrong (Indisch p356 t260: the 4th column not read, 22 'wrong' of 66 right)
    wrong = dropped = 0
    for i, row in enumerate(truth):
        if not pair[i]:
            wrong += len(row)
            continue
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, row, pair[i], autojunk=False).get_opcodes():
            if tag == "delete":
                dropped += i2 - i1
            elif tag == "replace":
                wrong += min(i2 - i1, j2 - j1)
                dropped += max(0, (i2 - i1) - (j2 - j1))
    return wrong, dropped


def _same_mark(a: str, b: str) -> bool:
    """Two runs of dots are the same 'not available' mark ('....' read for a printed '...': FAO p95, 70 of 84 'wrong');
    `quality` scores figures, not how many dots a reader wrote."""
    dots = lambda v: len(v) >= 2 and set(v.replace(" ", "")) <= set(".…·")
    return dots(a.strip()) and dots(b.strip())


_FOOTNOTE_LINE = re.compile(r"^\s*(?:\(\d{1,2}\)|\d{1,2}\)|[a-z]\)|[*†§]+)\s*\S")


def _looked_at(el: Element) -> bool:
    """Did anyone look at this element after its first reading: correct, drop, replace the base, or settle a doubt of their own
    (not one a check closed by itself)? An element nobody touched shows 0 repairs whether it is right or unseen."""
    ev = el.events()
    if sum(1 for e in ev if e["event"] == "adopt") > 1:
        return True
    return any(e["event"] in ("correct", "drop", "rename", "key") or
               (e["event"] == "resolve" and e.get("outcome") not in ("closes now", "superseded", "adopted")) for e in ev)


def cmd_quality(a):
    """How good was the first reading of each element, judged by the content as it now stands.
    For every element: who made the first reading, how many figure cells it had, and how many of
    them differ from the settled content (wrong digits, blanks for dots; a figure that sits in the
    wrong column of its own line is counted apart as a slide), plus whether the
    table had to be replaced whole by another reading. The record already holds all of this; it is
    only counted. Read down the pages, it shows whether later readings needed less repair.
    An element nobody corrected, replaced or settled a doubt on is listed but not counted in the
    totals: 0 repairs there may mean nobody looked."""
    rows = quality_rows(a.source, element=a.element, first_by=getattr(a, "first_by", None))
    by_reader, unseen = {}, {}
    for r in rows:
        if r.get("failed"):
            say(f"{r['ref']:38} first try failed ({r['n_read']} cells against {r['n_now']} settled; blank or degenerate) and was replaced: "
                "not judged as a reading")
            continue
        t = (by_reader if r["seen"] else unseen).setdefault(r["reader"], [0, 0, 0, 0])
        t[0] += r["total"]
        t[1] += r["wrong"]
        t[2] += 1
        t[3] += r["slid"]
    for r in sorted((r for r in rows if not r.get("failed")), key=lambda r: (r["page"], r["ref"])):
        say(f"{r['ref']:38} {r['reader']:28} {r['wrong']:5} of {r['total']:5} figure cells differ in rows it has, from the settled content "
            f"({r['wrong'] / max(1, r['total']):5.1%})  {r['how']}")
    say("")
    for reader, (total, wrong, n, slid) in by_reader.items():
        say(f"{reader}: {n} elements, {wrong} of {total} cells ({wrong / max(1, total):.1%})" + (f"; {slid} more figures in the wrong column" if slid else ""))
    for reader, (total, wrong, n, slid) in unseen.items():
        say(f"{reader}: {n} elements nobody corrected or confirmed ({total} cells), left out of the figure above")
    say("a first reading is judged against the content as settled by whoever looked; cells nobody corrected count as right")


def quality_rows(source: str, element: str | None = None, first_by: str | None = None) -> list[dict]:
    """`dig-a quality` as data, one dict per table element: page, ref, reader, first_at (when the first reading was made), total figure
    cells, wrong, slid, how, seen (somebody looked: counted in the totals), or failed=True for a failed try replaced by a typed table
    (R26: listed, never judged). `dig-a progress` bins these by the first reading's day (R42)."""
    from .element import match_cols, match_rows
    only = Ref.parse(source)          # a source, or a page or element of one
    s = lib.source(only.slug)
    F = numfmt.of(only.slug)
    rows_out = []
    page_text: dict = {}
    every = all_elements(s["slug"], pages=None if only.page is None else [only.page])
    page_others: dict = {}       # the labels of every element per page, once (they were gathered again for every element: 25 min on Mulhall)
    for e2 in every:
        page_others.setdefault(e2.ref.page, []).append((e2.ref, [_norm_label(v) for r2 in e2.state()["rows"].values() for v in r2.values()]))
    for el in every:
        if (element and el.ref.element != element) or (only.page is not None and el.ref.page != only.page) \
                or (only.element and el.ref.element != only.element):
            continue
        st = el.state()
        if st["kind"] != "table" or not st["rows"]:
            continue
        # R26: the first reading that read something; a blank or degenerate try replaced later is a failed try, not skipped rows
        from .viewer import failed_tries, first_reading_id
        evs_ = el.events()
        first_id = first_reading_id(el, evs_, st)
        first_ev = next(e for e in evs_ if e["event"] == "reading" and e["reading"] == first_id)
        if first_by and first_by.lower() not in str(first_ev.get("by", "")).lower():
            continue
        tries = failed_tries(el, first_id, evs_)
        rd0 = el.reading(first_id)
        from .readers import degenerate
        n_read = sum(1 for r in rd0["rows"] for v in r["cells"].values() if (v or "").strip())
        n_now = sum(1 for cells in st["rows"].values() for v in cells.values() if (v or "").strip())
        if st["base"] != first_id and (n_read < 0.25 * n_now or degenerate(rd0["columns"], rd0["rows"])):
            # the only machine reading came back blank or degenerate and the table was typed instead: a failed try, not a
            # reading that skipped rows (R26); listed, left out of the totals
            rows_out.append({"page": el.ref.page, "ref": str(el.ref), "failed": True, "n_read": n_read, "n_now": n_now, "first_at": first_ev.get("at")})
            continue
        first = el.reading(first_id)
        reader = first["method"]["reader"] + (f" ({first['method'].get('prompt_version', '')}{', example' if first['method'].get('example') else ''})" if first["method"]["reader"] == "vlm" else "")
        cols = [c["id"] for c in st["columns"]][1:]
        total = sum(1 for cells in st["rows"].values() for c in cols if (cells.get(c) or "").strip())
        slid, notes_rows = 0, 0
        if len(first["columns"]) != len(st["columns"]):
            # laid out differently: compare the figures of each line in order, ignoring which column they sit in, so a reading
            # with one extra column is not counted 100% wrong (wave reports: typed replacements looked like total failures)
            wrong, dropped = _figures_wrong(st, first, cols, split=True)
            how = "laid out wrong (figures compared in line order)" + (f"; {dropped} figures not read (a column left out: not counted as wrong)" if dropped else "")
            has = lambda cells, cs: any(re.search(r"\d", str(cells.get(c) or "")) for c in cs)
            missing = max(0, sum(has(c, cols) for c in st["rows"].values()) - sum(has(r["cells"], [c["id"] for c in first["columns"]][1:]) for r in first["rows"]))
            added = max(0, sum(has(r["cells"], [c["id"] for c in first["columns"]][1:]) for r in first["rows"]) - sum(has(c, cols) for c in st["rows"].values()))
        else:
            rowmap, colmap = match_rows(st, first), match_cols(st, first)
            theirs = {r["id"]: r["cells"] for r in first["rows"]}
            wrong, missing, added = 0, 0, 0
            back = {v: k for k, v in colmap.items()}
            # rows the reading lacks or invented are counted apart from wrong figures: a half with a missing block is not 100% misread
            hasfig = lambda cells, cs: any(re.search(r"\d", str(cells.get(c) or "")) for c in cs)
            if el.ref.page not in page_text:
                page_text[el.ref.page] = {}
            others = " ".join(v for ref2, vs in page_others.get(el.ref.page, []) if ref2 != el.ref for v in vs)
            for r in first["rows"]:
                if r["id"] in rowmap.values() or not hasfig(r["cells"], list(colmap.values())):
                    continue
                label = (r["cells"].get(first["columns"][0]["id"]) or "").strip()
                if _FOOTNOTE_LINE.match(label) or (len(_norm_label(label)) >= 8 and _norm_label(label) in others):
                    notes_rows += 1         # a footnote or heading line read as a row: held by another element of the page, not an invented row
                else:
                    added += 1
            for rid, cells in st["rows"].items():
                if rid not in rowmap:
                    missing += hasfig(cells, cols)
                    continue
                trow = theirs.get(rowmap.get(rid), {})
                for c in cols:
                    now = (cells.get(c) or "").strip()
                    if not now:
                        continue
                    was = (trow.get(colmap.get(c)) or "").strip()
                    if not _same(was, now, F) and not _same_mark(was, now) and not (was == "" and now == ""):
                        d = re.sub(r"\D", "", now)
                        if len(d) >= 2 and any(re.sub(r"\D", "", str(v or "")) == d and re.sub(r"\D", "", cells.get(back.get(k), "") or "") != d
                                               for k, v in trow.items() if k != colmap.get(c)):
                            slid += 1       # the figure is in the line, one column off (and that column's own settled figure is another): structure, not digits
                        else:
                            wrong += 1
            how = "replaced whole" if st["base"] != first_id else ""
        if slid:
            how = (f"{slid} figures in the wrong column (structure, not counted as wrong); " + how).strip()
        if tries:
            how = (f"{tries} failed tr{'ies' if tries > 1 else 'y'} before it (blank or degenerate, replaced: not counted); " + how).strip()
        if notes_rows:
            how = (f"{notes_rows} footnote/heading lines read as rows (held elsewhere, not counted as added); " + how).strip()
        if missing or added:
            how = (f"rows missing {missing}, added {added}; " + how).strip()
        seen = _looked_at(el)
        if not seen:
            how = ("NOT JUDGED: nobody corrected or confirmed it, 0 may mean unseen; " + how).strip()
        rows_out.append({"page": el.ref.page, "ref": str(el.ref), "reader": reader, "machine": first["method"]["reader"] in ("vlm", "textlayer", "ocr")
                         or first["method"]["reader"] in readers.configured(), "first_at": first_ev.get("at"), "total": total, "wrong": wrong,
                         "slid": slid, "missing": missing, "added": added, "how": how, "seen": seen})
    return rows_out


def _norm_label(t: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", t or "")
    return "".join(ch for ch in t.lower() if ch.isalnum())


def cmd_diff(a):
    """Cell by cell, an element as settled in this library against the same element in another library
    (a trial run on a copy, a colleague's library). Rows and columns are taken by position."""
    import os
    ref = Ref.parse(a.ref).need("page", "element")
    mine = Element(ref).must_exist().state()
    old = os.environ.get("FOLIO_HOME")
    os.environ["FOLIO_HOME"] = a.other
    try:
        other_el = Element(lib.Ref(ref.slug, ref.page, ref.element))
        if not other_el.exists():
            raise FolioError(f"{a.other} has no {ref}")
        theirs = other_el.state()
    finally:
        if old is None:
            os.environ.pop("FOLIO_HOME")
        else:
            os.environ["FOLIO_HOME"] = old
    cols = [c["id"] for c in mine["columns"]]
    tcols = [c["id"] for c in theirs["columns"]]
    a_rows, b_rows = list(mine["rows"].values()), list(theirs["rows"].values())
    n = diff = 0
    for i in range(max(len(a_rows), len(b_rows))):
        ra = a_rows[i] if i < len(a_rows) else {}
        rb = b_rows[i] if i < len(b_rows) else {}
        for j in range(max(len(cols), len(tcols))):
            x = (ra.get(cols[j]) if j < len(cols) else "") or ""
            y = (rb.get(tcols[j]) if j < len(tcols) else "") or ""
            if not x and not y:
                continue
            n += 1
            if not _same(x.strip(), y.strip(), numfmt.of(ref.slug)):
                diff += 1
                if diff <= a.max:
                    say(f"  row {i + 1} {cols[j] if j < len(cols) else tcols[j]}: here {x!r}, there {y!r}")
    say(f"{ref}: rows here {len(a_rows)}, there {len(b_rows)}; {diff} of {n} cells differ")


def cmd_coverage(a):
    """Every printed line held by the part that stands where it is printed (coverage.py, docs/coverage.md). The page's words (as read
    on the scan, else the rough layer) are each held by a unit of a part whose place holds them and whose text spells them. Lines no
    unit holds at their place are listed, however often their words are printed elsewhere on the page; a line held only by the text of
    a unit whose place is unknown is said apart, as the weaker statement it is."""
    from . import coverage
    ref = Ref.parse(a.ref).need("page")
    slug, page = ref.slug, ref.page
    without = [w for x in (getattr(a, "without", None) or []) for w in x.split(",") if w]
    r = coverage.page(slug, page, ignore=without, run_ocr=True)
    if not r["available"]:
        raise FolioError(f"{slug}/p{page}: {r['why']}")
    if getattr(a, "json", False):
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return
    if getattr(a, "figures", False):
        fc = pin.page_figures(slug, page)
        if fc is None:
            say(f"  figures: no word boxes stored for this page (dig-a ocr {slug} {page})")
        else:
            say(f"  figures: {fc['figures']} figure words printed; {fc['by_box']} lie in a pinned cell, {fc['by_value']} equal a settled figure of the page, "
                f"{fc['unclaimed']} are held nowhere ({len(fc['lines'])} lines)")
            for l in fc["lines"]:
                say(f"    figures held nowhere (y≈{l['y']:.0f}‰): {l['text']}")
    if r["not_counted"]:
        say(f"  ({', '.join(x.rsplit('/', 1)[-1] for x in r['not_counted'])} not counted: a copy of the rough layer or a working read, not a part)")
    if without:
        say(f"  (as if {', '.join(without)} were not there)")
    parts = [x.rsplit("/", 1)[-1] for x in r["parts"]]
    say(f"{slug}/p{page}: {len(parts)} elements ({', '.join(parts) or 'none'}); {r['held_words']} of {r['words']} printed words are held "
        f"where they are printed ({r['held_words'] / max(1, r['words']):.0%})")
    from . import blank as _Bl
    bl = _Bl.said(slug, page)
    if bl:
        why_not = _Bl.why_not(slug, page)
        say(f"  said to print nothing, by {bl.get('by')}: {bl.get('seen')}" + (f" (NO LONGER HOLDS: {why_not})" if why_not else
                                                                               " (hand-in takes the page as complete with no element)"))
    aside = r["set_aside"]
    why = {"unsure": "the OCR unsure of them", "upright": "standing upright (print across the grain)", "summed": "boxes too wide for their letters"}
    if sum(aside.values()):
        say(f"  {sum(aside.values())} words set aside, not taken as printed: " + ", ".join(f"{v} {why[k]}" for k, v in aside.items() if v))
    if r["unsure"]:
        say("  NOT CHECKED: the OCR is unsure of most of this page's words, so no line can be said held or not. Look at the page against its "
            f"parts yourself (dig-a view {slug}/p{page}); the unit's list asks it (refresh item `held`). Not refused, not covered.")
    short = lambda x: x.split("/", 2)[-1] if x else ""
    stand, done = coverage.answered(slug, r)
    for u in stand:
        say(f"  not held (y≈{u['y']}‰): {u['text'][:150]}   [{u['key']}" + (f"; its words are held elsewhere on the page, e.g. by "
            f"{short(u.get('by'))}, not here" if u["how"] == "elsewhere" else "") + (f"; asked again: {u['asked_again']}" if u.get("asked_again") else "") + "]")
    for u, ans in done:
        claim = f"held by {', '.join(ans['held_by'])}" if ans.get("held_by") else f"not print: {ans.get('not_print')}"
        say(f"  answered (y≈{u['y']}‰): {u['text'][:150]}   [{u['key']}; {claim}; by {ans.get('by')}: {ans.get('because')}]")
    for u in r["unheld"]:
        if u["how"] == "misplaced":
            say(f"  misplaced? (y≈{u['y']}‰): {u['text'][:150]}   [{u['key']}; {short(u['by'])} spells it but stands where "
                f"{short(u.get('with'))} is printed: one of them is placed on the other's print]")
    if getattr(a, "text_only", False):
        for u in r["text_only"]:
            say(f"  by text only, place unknown (y≈{u['y']}‰): {u['text'][:150]}   [{short(u.get('by'))}]")
    elif r["text_only"]:
        say(f"  {len(r['text_only'])} lines held by text only, place unknown (a part or line with no place): --text-only lists them")
    refused = stand
    if r["unsure"]:
        return
    if not refused:
        say("  no whole line is unaccounted for" + (" (the lines above are held, or their holder's place is to check)" if r["unheld"] or r["text_only"] else ""))
    elif r["left_out"]:
        say(f"  left out on purpose on this page (method/): {'; '.join(r['left_out'])[:300]}")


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
    mine = {e["id"] for e in events if e["event"] == "issue"}       # settlements and suggestions name the issue, not the cell
    notes_here = {e["n"] for e in events if e["event"] == "note"}
    events = sorted(events + [e for e in el.events() if (e["event"] in ("resolve", "resettle", "decide", "cite", "waits") and e.get("issue") in mine)
                              or (e["event"] == "cite" and e.get("note") in notes_here)], key=lambda e: e["n"])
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
    label = label_of(now["columns"], now["rows"][ref.row], numfmt.of(ref.slug))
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
                + (f" [seen: {e['seen']}]" if e.get("seen") else " [not seen: decided by vote of readings]" if (e.get("evidence") or {}).get("basis") == "vote" else "")
                + (f" [crop: {el.dir / e['evidence']['crop']}]" if (e.get("evidence") or {}).get("crop") else ""))
        elif k == "issue":
            status = "OPEN" if now["issues"][e["id"]]["open"] else f"settled: {now['issues'][e['id']].get('outcome')}"
            say(f"  n{e['n']} issue {e['id']} on {e.get('col') or 'the row'} ({e['found_by']}, {status}) by {e['by']} — {e['reason']}")
            tried = (now["issues"][e["id"]].get("detail") or {}).get("said")
            if tried:       # R50: what dig-a tried to explain the failing sum
                say(f"           tried: {tried}")
        elif k in ("resolve", "resettle"):
            say(f"  n{e['n']} {'settled' if k == 'resolve' else 'settled again'} {e['issue']}: "
                + (f"{(e.get('before') or {}).get('outcome')} -> " if k == "resettle" else "") + f"{e['outcome']} by {e['by']}"
                + (f" — {e['note']}" if e.get("note") else "") + (f" [seen: {e['seen']}]" if e.get("seen") else "")
                + (f" [cites: {_cites_say(e['cites'])}]" if e.get("cites") else ""))
        elif k == "checked":         # c010: checked against the print with no doubt open
            say(f"  n{e['n']} checked against the print: {e.get('outcome') or 'as printed'} ('{e.get('value')}') by {e['by']}"
                + (f" — {e['note']}" if e.get("note") else "") + f" [seen: {e.get('seen')}]")
        elif k == "cite":
            say(f"  n{e['n']} {e.get('issue') or 'note n' + str(e.get('note'))} cites {_cites_say(e['cites'])} ({e['by']})")
        elif k == "waits":           # R110
            say(f"  n{e['n']} {e['issue']} waits on " + (", ".join(w["ref"] + (f" ({w['what']})" if w.get("what") else "") for w in e.get("waits_on") or [])
                                                        or "nothing elsewhere any more") + f" ({e['by']})")
        elif k == "decide":
            say(f"  n{e['n']} suggestion by {e['by']}: {e['decision']}" + (f" [suggested value: {e['use']}]" if e.get("use") else ""))
        elif k == "suggestion":
            say(f"  n{e['n']} suggestion {e['verdict']} by {e['by']}")
        elif k == "note":
            say(f"  n{e['n']} note on {e.get('col') or 'the row'} by {e['by']}: {e['text']}")
    for i in now["issues"].values():
        if i["open"] and i.get("row") == ref.row and ref.col and i.get("col") not in (ref.col, None):
            say(f"  nearby   open issue {i['id']} on {i['col']} in this row ({i['found_by']}): {i['reason']}")
    if not events:
        say("  history  no corrections, doubts or notes on this yet: the value is exactly what the reading produced")
    say(f"  look     dig-a view {ref}" + (f"   ({where['how']})" if where else "   (place on the page unknown; the whole page is shown)"))


# ---- doubting and repairing ----------------------------------------------------

def _fmt(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{round(x, 6):g}" if abs(x) < 1e6 else f"{x:.2f}"


def cmd_identity(a):
    """Check identities the table states about itself, line by line (columns) or column by column (group lines), and list
    every place one fails. Says where to look, not what to write: a failing line is a misread, a slid line, or a misprint."""
    el = Element(Ref.parse(a.ref)).must_exist()
    st, src = el.state(), lib.source(el.ref.slug)
    ids = list(st["rows"])
    span = lambda spec, order: (order[order.index(spec.split(":")[0]):order.index(spec.split(":")[-1]) + 1] if spec else None)
    try:
        rows = span(a.rows, ids)
        cols = span(a.cols, [c["id"] for c in st["columns"]])
    except ValueError:
        raise FolioError(f"--rows/--cols must name ids of {el.ref} as `dig-a show` prints them (rows {ids[0]}..{ids[-1]})")
    tol = checks.tolerance(a.tol)
    by = lib.who(a.by or "dig-a identity")
    failed = 0
    for expr in a.exprs:
        try:
            res = checks.check_identity(st, expr, numfmt.of(el.ref.slug), tol, rows, cols)
        except ValueError as e:
            raise FolioError(str(e))
        word = {"Eq": "differ by", "GtE": "short by", "LtE": "over by", "Gt": "short by", "Lt": "over by"}
        for b in res["bad"]:
            d = b["diff"] if b["op"] != "GtE" and b["op"] != "Gt" else -b["diff"]
            where = f"{el.ref}/{b['row']}" + (f"/{b['col']}" if res["mode"] == "rows" else "")
            say(f"{where} {b['label'][:30]!r}: {b['texts'][0]} = {_fmt(b['left'])}, {b['texts'][1]} = {_fmt(b['right'])} ({word[b['op']]} {_fmt(d)})")
        unit = "lines" if res["mode"] == "columns" else "columns"
        say(f"'{expr}': {res['checked']} {unit} checked, {len(res['bad'])} fail (tolerance {a.tol or 0}), {res['unknown']} with '?' digits, crosses or text")
        failed += len(res["bad"])
        if a.flag:
            found_by, raised = f"identity:{expr}", 0
            for b in res["bad"]:
                iss = el.issue(b["row"], b["col"], f"'{expr}' fails here: {b['texts'][0]} = {_fmt(b['left'])}, {b['texts'][1]} = {_fmt(b['right'])}; "
                               f"the slip may be in any cell of the identity, or a misprint", by, found_by=found_by,
                               detail={"expr": expr, "left": b["left"], "right": b["right"]})
                raised += bool(iss)
            bad = {(b["row"], b["col"]) for b in res["bad"]}
            now = el.state()
            for i in el.open_issues():
                if i["found_by"] == found_by and held_by_restoring(now, i):
                    say(f"  kept {i['id']} on {i['row']}/{i['col']}: restored to {i['use']} by a claim dig-a checks; the cell is still held")
                    continue
                if i["found_by"] == found_by and (i.get("row"), i.get("col")) not in bad:
                    el.resolve(i["id"], "closes now", by, note=f"at v{el.version()} '{expr}' holds here")
                    say(f"  settled {i['id']} on {i['row']}/{i['col']}: the identity holds now")
            say(f"  {raised} doubts raised (found_by {found_by})")
    return 1 if failed else 0


def _cites_of(el, a, st: dict | None = None) -> list:
    """R52: the --cites targets of a command, checked (each must exist) and resolved to what is stored (cite.py)."""
    from . import cite
    return cite.parse_many(el.ref, st or el.state(), getattr(a, "cites", None))


def _waits_of(el, a) -> list:
    """R110: the --waits-on places of a command, checked (waits.parse): a place already read is refused, settle with it or cite it."""
    from . import waits
    return waits.parse_many(el.ref, getattr(a, "waits_on", None))


def _record_waits(el, issue_ids, ws: list, by: str, a=None, text: str | None = None) -> None:
    """R110: record the places the doubts wait on; or, with none given, point at the map when the words say another place would settle
    the doubt."""
    from . import waits
    if ws:
        for iid in issue_ids:
            el.waits(iid, ws, by)
        say(f"  waits on {', '.join(w['ref'].split('/', 1)[1] + (' (' + w['what'] + ')' if w.get('what') else '') for w in ws)}: when that "
            "place is read, the doubt goes back on this unit's refresh list (dig-a waits " + el.ref.slug + ")")
    elif text and waits.SAID.search(text) and not getattr(a, "cites", None) and not getattr(a, "settled_by", None):
        say(f"  your words say print elsewhere would settle this ('{waits.SAID.search(text).group(0)}'): go and read it now if the "
            f"unit can afford it (the book's map first: dig-a map {el.ref.slug} --for {el.ref}/ROW[/COL]); else record the place: "
            "--waits-on pN[/ELEMENT][:what it shows] (docs/review.md, R110)")


def _codes_of(a) -> tuple[list, list]:
    """R45: the --why and --evidence codes of a command, checked against reasons.toml (an unknown code is refused with the list)."""
    return reasons.parse("why", getattr(a, "why", None)), reasons.parse("evidence", getattr(a, "evidence", None))


def cmd_reasons(a):
    """R45: the reason codes. No ref: the list. REF --issue iNNN --why/--evidence: record (replace) a doubt's codes.
    --other: doubts coded 'other', grouped (a project step turns recurring ones into codes). --coverage: coded share per book and kind.
    --backfill: code the doubts written before the codes by reasons.RULES, where a rule is sure."""
    books = [a.ref] if a.ref and "/" not in a.ref else reasons.all_books()
    if a.other:
        gs = reasons.others(books)
        say(f"{sum(g['count'] for g in gs)} doubts coded 'other' in {len(gs)} groups" + (": a recurring one becomes a code (docs/harness.md, R45)" if gs else ""))
        for g in gs:
            say(f"  {g['count']:3d}x  {'/'.join(g['axes'])}  {', '.join(g['books'])}: {g['text'][:200]}", *(f"        {x}" for x in g["items"][:5]))
        return
    if a.coverage or a.backfill:
        if a.backfill:
            n = {}
            for slug in books:
                for el, i, kind, evs in reasons.review_issues(slug):
                    if i.get("why") and i.get("evidence"):
                        continue
                    note = next((e.get("note") for e in evs if e["event"] == "resolve" and e["issue"] == i["id"]), None)
                    got = reasons.classify(i, note, held=kind == "held")
                    w = None if i.get("why") or not got["why"] else got["why"]
                    e = None if i.get("evidence") or not got["evidence"] else got["evidence"]
                    c = n.setdefault((slug, kind), [0, 0, 0])
                    c[0] += 1
                    if w is None and e is None:
                        continue
                    c[1] += w is not None
                    c[2] += e is not None
                    if not a.dry_run:
                        el.reason(i["id"], a.by or "dig-a reasons --backfill", why=w, evidence=e, source=reasons.BACKFILL, auto=True)
            for (slug, kind), (t, w, e) in sorted(n.items()):
                say(f"  {slug:28s} {kind:9s} lacking a code {t:4d}: why coded {w:4d}, evidence coded {e:4d}" + ("  (dry run)" if a.dry_run else ""))
        cov = reasons.coverage(books)
        tot = {}
        for slug, kinds in sorted(cov.items()):
            for kind, c in sorted(kinds.items()):
                say(f"{slug:28s} {kind:9s} {c['items']:4d} items: why {c['why']:4d} ({100 * c['why'] // max(c['items'], 1)}%), "
                    f"evidence {c['evidence']:4d}, other {c['other']}")
                t = tot.setdefault(kind, [0, 0, 0, 0])
                for k, x in enumerate((c["items"], c["why"], c["evidence"], c["other"])):
                    t[k] += x
        for kind, (i, w, e, o) in sorted(tot.items()):
            say(f"{'all books':28s} {kind:9s} {i:4d} items: why {w:4d} ({100 * w // max(i, 1)}%), evidence {e:4d}, other {o}")
        return
    if a.ref:
        ref = Ref.parse(a.ref).need("page", "element")
        el = Element(ref).must_exist()
        if not a.issue:
            raise FolioError("REF --issue iNNN --why … [--evidence …]: the doubt to code (dig-a issues lists them)")
        why, evidence = _codes_of(a)
        if a.why is None and a.evidence is None and getattr(a, "cites", None):      # R52: only citations added to the doubt
            ev = el.cite(_cites_of(el, a), lib.who(a.by), issue=a.issue)
            say(f"{el.ref} {a.issue}: " + (f"cites {_cites_say(ev['cites'])}" if ev else "already cites that"))
            return
        if "other" in why + evidence and not a.text:
            raise FolioError("'other' needs --text saying why: it is counted for a project step")
        el.reason(a.issue, lib.who(a.by), why=why if a.why is not None else None, evidence=evidence if a.evidence is not None else None, text=a.text,
                  cites=_cites_of(el, a))
        say(f"{el.ref} {a.issue}: why {', '.join(why) or '-'}; evidence {', '.join(evidence) or '-'}")
        return
    v = reasons.vocab()
    for axis in ("why", "evidence", "check"):
        say(f"{axis}:" + ("   (from found_by, never typed)" if axis == "check" else ""))
        for c, d in v[axis].items():
            say(f"  {c:15s} {d['label']:15s} [{d['group']}] {d['means']}")


def cmd_cite(a):
    """R52 citations and R36 footnote marks. REF --issue iNNN | --note-n N --cites …: add citations. BOOK --backfill [--dry-run]: link the
    explanations written before citations to the footnote they name. BOOK --marks: footnote marks linked to a footnote, per book.
    BOOK --uncited: settlements and notes that name a footnote, heading or table with no citation."""
    from . import cite
    if a.ref and "/" in a.ref and not (a.backfill or a.marks or a.uncited):
        ref = Ref.parse(a.ref).need("page", "element")
        el = Element(ref).must_exist()
        if not a.cites or not (a.issue or a.note_n):
            raise FolioError("REF --issue iNNN (or --note-n N) --cites TARGET [--cites …]")
        ev = el.cite(_cites_of(el, a), lib.who(a.by), issue=a.issue, note=a.note_n)
        say(f"{el.ref} {a.issue or 'n' + str(a.note_n)}: " + (f"cites {_cites_say(ev['cites'])}" if ev else "already cites that"))
        return
    books = [a.ref.split("/")[0]] if a.ref else reasons.all_books()
    for slug in books:
        if a.backfill:
            r = cite.backfill(slug, write=not a.dry_run, by=a.by or "dig-a cite --backfill")
            say(f"{slug:28s} explanations naming a footnote {r['named']:4d}: linked doubts {r['doubts']}, notes {r['notes']}; mark not found {len(r['unfound'])}"
                + ("  (dry run)" if a.dry_run else ""))
            if a.list:
                for x in r["linked"]:
                    say(f"    + {x}")
                for x in r["unfound"]:
                    say(f"    ? {x}")
        if a.marks:
            n = cite.coverage(slug)
            tot, ok = n["cell_marks"] + n["head_marks"], n["cell_linked"] + n["head_linked"]
            say(f"{slug:28s} tables {n['tables']:5d}, with marks {n['with_marks']:4d}; marks {tot:5d}: linked {ok:5d}, said to have none "
                f"{n['said_none']:4d}, unlinked {len(n['unlinked']):4d} (cells {n['cell_linked']}/{n['cell_marks']}, header {n['head_linked']}/"
                f"{n['head_marks']}; linked by " + ", ".join(f"{k} {v}" for k, v in sorted(n["via"].items(), key=lambda x: str(x[0]))) + ")")
            if a.list:
                for x in n["unlinked"]:
                    say(f"    unlinked {x}")
        if a.uncited:
            from .element import all_elements
            k = 0
            for el in all_elements(slug):
                st = el.state()
                if not st["base"]:
                    continue
                for x in cite.uncited(el, st):
                    k += 1
                    if a.list:
                        say(f"    {el.ref} {x}")
            say(f"{slug:28s} explanations naming a footnote, heading or table with no citation: {k}")


def cmd_name(a):
    """R46: an element's name for a reader. REF --printed TEXT (number and title as printed) or --ours TEXT (our words).
    BOOK --missing: elements with no name; --coverage: named share per book; --backfill: names from the print where a rule is sure."""
    from . import names
    if a.ref and "/" in a.ref and not (a.missing or a.coverage or a.backfill):
        ref = Ref.parse(a.ref).need("page", "element")
        el = Element(ref).must_exist()
        if bool(a.printed) == bool(a.ours):
            st = el.state()
            if st.get("name"):
                say(f"{el.ref}: {st['name']}  ({st['name_src']})")
                return
            raise FolioError("give --printed \"Table 57C · title\" (as the page prints it) or --ours \"short description\" (docs/names.md)")
        ev = el.set_name(a.printed or a.ours, "printed" if a.printed else "ours", lib.who(a.by))
        say(f"{el.ref}: named '{ev['name']}' ({ev['src']})")
        return
    books = [a.ref.split("/")[0]] if a.ref else reasons.all_books()
    if a.missing:
        pages = None
        if a.ref and "/" in a.ref:
            r = Ref.parse(a.ref)
            pages = [r.page] if r.page else None
        n = 0
        for slug in books:
            for e in names.unnamed(slug, pages):
                say(f"  {e.ref}")
                n += 1
        say(f"{n} elements without a name: dig-a name REF --printed \"…\" | --ours \"…\" (docs/names.md)")
        return
    if a.backfill:
        from collections import defaultdict
        for slug in books:
            mp = lib.read_map(slug)
            by_page = defaultdict(list)
            for e in all_elements(slug):
                by_page[e.ref.page].append(e)
            state, got = {}, defaultdict(int)
            for page in sorted(by_page):
                live = [e for e in by_page[page] if e.state()["base"]]
                found = names.page_names(slug, page, live, mp, state)
                for e in live:
                    if e.state().get("name") or e.ref.element not in found:
                        continue
                    n, src, rule = found[e.ref.element]
                    got[rule] += 1
                    if a.dry_run:
                        say(f"  {e.ref}  {src:7s} {n}")
                    else:
                        e.set_name(n, src, a.by or "dig-a name --backfill", source=f"backfill-v1:{rule}", auto=True)
            say(f"{slug}: named {sum(got.values())} ({', '.join(f'{k} {v}' for k, v in sorted(got.items()))})" + ("  (dry run)" if a.dry_run else ""))
    for slug, c in names.coverage(books).items():
        named = c["printed"] + c["ours"]
        say(f"{slug:28s} {c['elements']:5d} elements: named {named:5d} ({100 * named // max(c['elements'], 1)}%; printed {c['printed']}, ours {c['ours']})")


FACT_ARGS = ("relation", "same", "crop", "read", "candidates", "fact_file")      # R114: the fields of a fact (facts.spec_of)


def cmd_flag(a):
    ref = Ref.parse(a.ref).need("page", "element")
    el = Element(ref).must_exist()
    st = el.state()
    if ref.row and ref.row in st["rows"]:      # say which line it is, so a flag on the wrong row is noticed at once
        say(f"  line: {label_of(st['columns'], st['rows'][ref.row], numfmt.of(ref.slug))!r}" + (f"; column {next((c.get('name') or c['id'] for c in st['columns'] if c['id'] == ref.col), ref.col)!r} ({ref.col}), cell now {st['rows'][ref.row].get(ref.col)!r}" if ref.col else ""))
    if ref.row in st["rows"] and ref.col and not (st["rows"][ref.row].get(ref.col) or "").strip():
        say(f"  WARNING: this cell is empty. A doubt about a figure belongs on the cell that holds it; check the row (French p227 left: a doubt filed on "
            f"the item heading row, not the country row, 77 of 358 open cell doubts sat on an empty cell). dig-a view {ref} shows the line.")
    why, evidence = _codes_of(a)
    if not why and not reasons.why_of_check(a.found_by) and reasons.check_of(a.found_by) == "look":
        raise FolioError(f"say why with --why CODE[,CODE] (R45): {reasons.listing('why')}. None fits: --why other, and --reason says it.")
    ws = _waits_of(el, a)
    reason = facts.short(a.reason, "--reason")
    fact = facts.build(el, st, ref.row, ref.col, "doubted", (st["rows"].get(ref.row) or {}).get(ref.col) if ref.row and ref.col else None,
                       facts.spec_of(a))          # R114: what the doubt rests on, as fields dig-a checks
    iss = el.issue(ref.row, ref.col, reason, lib.who(a.by), found_by=a.found_by, why=why, evidence=evidence, cites=_cites_of(el, a, st),
                   fact=fact)
    say((f"raised {iss['id']} on {ref}: {a.reason}" + (f"  [{', '.join(iss.get('why') or [])}]" if iss.get("why") else "")) if iss else "that doubt is already open")
    if iss:
        _record_waits(el, [iss["id"]], ws, lib.who(a.by), a, a.reason)
        if fact:
            say(f"  fact: {facts.say(fact)}")


def cmd_check(a):
    el = Element(Ref.parse(a.ref)).must_exist()
    by = lib.who(a.by or "dig-a check")
    if a.dry_run:     # look without writing: no doubt raised or settled (project step 7 left 20 false doubts while testing a rule)
        el._append = lambda *x, **k: {"n": 0, "id": None}
        el.issue = lambda *x, **k: None
        el.resolve = lambda *x, **k: None
        say("dry run: nothing is written")
    st0 = el.state()
    dec = numfmt.of(el.ref.slug)          # how the book prints its figures (R80)
    rels = checks.table_sums(st0, dec, lib.source(el.ref.slug).get("sum_tolerance"))
    side0 = explain.pin_cells(pin.load(el, st0)) if pin.sidecar_path(el).exists() else {}
    raised = 0
    for r in rels:
        span = "+".join(r["members"]) if r["of"] in ("blocks", "totals") or r["of"].startswith("every") else f"{r['members'][0]}..{r['members'][-1]}" if len(r["members"]) > 1 else r["members"][0]
        op = "mean" if r["of"] == "mean" else "sum"
        if r.get("terms"):        # found from the recorded totals (checks.block_sums): one total figure, its lines maybe in another column
            span += f" in {r['member_col']}" if r.get("member_col") else ""
            say(f"row {r['total']}/{r['at']}" + (f"+{r['sub_col']} (1 = {r['radix']})" if r.get("radix") else "") + f" = sum of {span} ({r['of']}; this kind closes in {r['family'][0]} of {r['family'][1]} in the table): "
                + (f"{r['unbelieved']}; too few of this kind close in this table to rely on it, so no doubt is raised: look yourself" if r.get("unbelieved") else
                   "not checked, not fully read or no unit known: " + ", ".join(r["unchecked"]) if r.get("unchecked") else "holds" if r["matches"]
                   else "closes with the lines of " + ", ".join(r["through"]) + " in place of their printed totals: the slip is there, no doubt raised here" if r.get("through")
                   else "within the printed rounding" if r["near"] else "a yield (per area or per head): no sum, no doubt raised" if r.get("rate")
                   else "does not close"))
        else:
            say(f"{r['axis'][:-1]} {r['total']} = {op} of {span}: holds in {r['matches']}/{r['comparable']}")
        if r.get("near") and not r.get("terms"):
            say("    within sum_tolerance, no doubt raised: " + ", ".join(f"{b['row']}/{b['col']} {b['printed']} vs {b['sum']}" for b in r["near"]))
        if r.get("rate") and not r.get("terms"):
            say("    a yield (per area or per head) does not add, no doubt raised: " + ", ".join(f"{b['row']}/{b['col']}" for b in r["rate"]))
        if r.get("unread"):
            say("    not checked where a cell of the sum is not fully read (?): " + ", ".join(f"{b['row']}/{b['col']}" for b in r["unread"]))
        if r.get("unfigured"):
            say("    not checked where the total is not a figure: " + ", ".join(f"{b['row']}/{b['col']} '{b['text']}'" for b in r["unfigured"]))
        for line in checks.span_reading_text(r):
            say("    " + line)
        for b in r.get("span_closes", []):
            say(f"    closes at {b['row']}/{b['col']} with {b['reading']} (printed {b['printed']}; held as stored it would be {b['sum']}): no doubt raised")
        for b in r["bad"]:
            # R50: before the doubt is left for a person, try to explain it (a look-alike digit, a dropped line, a carried gap);
            # what was tried and the one explanation found go with the doubt; nothing is changed
            tried = explain.attempt(st0, r, b, rels, dec, side0, lambda x, y: el.readings_of_cell(x, y, st0)) if op == "sum" else None
            nf = b.get("not_figures") or []
            nf_said = ("; " + ", ".join(f"{x['row']}/{x['col']} reads '{x['text']}', not a figure, and counts as nothing" for x in nf[:3])
                       + (f" (and {len(nf) - 3} more)" if len(nf) > 3 else "")) if nf else ""
            iss = el.issue(b["row"], b["col"], f"states {b.get('printed_text', b['printed'])}, but the {op} of {span} is {b.get('sum_text', b['sum'])} (off by {b.get('diff_text', round(b['printed'] - b['sum'], 1))}); "
                           f"the slip may be here or in any line of the sum{nf_said}", by, found_by=f"check:{op}",
                           detail={"members": r["members"], "axis": r["axis"], "printed": b["printed"], "sum": b["sum"],
                                   **({k: r[k] for k in ("member_col", "radix", "sub_col", "of") if r.get(k)} if r.get("terms") else {}),
                                   **({k: b[k] for k in ("printed_text", "sum_text", "diff_text") if b.get(k)}), **(tried or {})})
            raised += bool(iss)
            if tried and not iss:
                for o in el.open_issues(b["row"], b["col"]):
                    if o.get("found_by") == "check:sum" and o.get("col") == b["col"]:
                        el.explain(o["id"], tried, by)
            if tried:
                say(f"    tried: {tried['said']}")
            cname = next((c.get("name") for c in el.state()["columns"] if c["id"] == b["col"] and c.get("name") not in (None, b["col"])), None)
            say(f"    does not close at {el.ref}/{b['row']}/{b['col']}" + (f" ({cname})" if cname else "") + f": printed {b.get('printed_text', b['printed'])}, {op} {b.get('sum_text', b['sum'])}" + ("" if iss else "  (already raised, or looked at and left as printed)"))
    # a sum doubt an agent or a book's script raised gets the same attempt, on the sum it is about (Mappas c010: the reviewer saw no
    # possible causes on a total the book script doubted; French c138/c218/c222: listed as 'never tried' after every decision)
    st_now = el.state()
    for i, att in _attempt_others(el, st_now, [i for i in el.open_issues() if explain.raised_elsewhere(i)], rels, dec, side0):
        el.explain(i["id"], att, by)
        say(f"    {i['id']} on {el.ref}/{i['row']}/{i['col']} (raised by {i.get('found_by') or 'hand'}): {att['said'][:400]}")
    st = el.state()
    # printed percentages recomputed from the figures beside them (project step 14, Indisch t225)
    for r in checks.percent_relations(st, numfmt.of(el.ref.slug)):
        a_, b_ = r["members"]
        form = {"change": f"100 x ({a_} - {b_}) / {b_}", "share": f"100 x {a_} / {b_}", "share of line": f"100 x {a_} / {a_} of line {b_}"}[r["kind"]]
        say(f"column {r['total']} = {form} (a printed percentage): holds in {r['matches']}/{r['comparable']}")
        for b in r["bad"]:
            iss = el.issue(b["row"], b["col"], f"prints {b['printed']}%, but {form} gives {b['sum']}: the slip may be here or in a figure it is "
                           f"computed from", by, found_by="check:percent", detail={"members": r["members"], "kind": r["kind"], "printed": b["printed"], "sum": b["sum"]})
            raised += bool(iss)
            say(f"    does not hold at {el.ref}/{b['row']}/{b['col']}: printed {b['printed']}, computed {b['sum']}" + ("" if iss else "  (already raised)"))
        rels.append(r)
    # a column computed from another at a rate the table prints (a duty at 7 per cent of the value): recomputed line by line
    from . import repeats as _rp
    _fmt = numfmt.of(el.ref.slug)
    for r in checks.rate_relations(st, _fmt, _rp.of(el, st)):
        say(f"column {r['col']} = {r['base']} x the rate in {r['rate_col']}: holds in {r['holds']}/{r['of']}")
        bad = []
        for w in r["bad"]:
            pct, exp = f"{w['rate'] * 100:g}", round(w["expected"])
            printed, base = st["rows"][w["row"]].get(r["col"]), st["rows"][w["row"]].get(r["base"])
            iss = el.issue(w["row"], r["col"], f"prints {printed}, but {pct} % of {base} is {exp} (off by {round(w['off'])}): the slip may be here, "
                           f"in {base} or in the rate", by, found_by="check:rate",
                           detail={"base": r["base"], "rate_col": r["rate_col"], "rate": w["rate"], "printed": w["printed"], "sum": exp})
            raised += bool(iss)
            bad.append({"row": w["row"], "col": r["col"]})
            say(f"    does not hold at {el.ref}/{w['row']}/{r['col']}: printed {printed}, {pct} % of {base} is {exp}" + ("" if iss else "  (already raised)"))
        for w in r["held"]:
            say(f"    not read at {el.ref}/{w['row']}/{r['col']} ('{st['rows'][w['row']].get(r['col'])}'): {w['rate'] * 100:g} % of "
                f"{st['rows'][w['row']].get(r['base'])} is {round(w['expected'])} (evidence for a restoration: decide --settled-by rate:…)")
        rels.append({"bad": bad})
    # a cell of a column of figures that is not a figure as this book prints them: a stray character a reader put for a digit it did
    # not make out ('78!', '1!.445'); any sum counts it as nothing (anuario-es-1943 pdf 65, anuario-es-1932 pdf 126)
    figured = []
    grid = explain._grid(st, _fmt)
    sum_rels = [r for r in rels if r.get("axis") and r.get("total") is not None and "kind" not in r]
    for x in checks.stray_cells(st, _fmt):
        cell = (x["row"], x["col"])
        closes = []
        for orel, pos in explain._involving(sum_rels, cell):
            for rd, v in zip(x["reads"], x["values"]):
                if explain.gap(grid, orel, pos, {cell: v}) == 0:
                    closes.append((rd, f"the sum {'down' if orel['axis'] == 'rows' else 'across'} at "
                                       f"{explain._colname(st, pos) if orel['axis'] == 'rows' else explain._label(st, pos, _fmt)}"))
        best = (closes[0][0] if closes else x["reads"][0]) if x["reads"] else None
        shut = sorted({w for rd, w in closes if rd == best})
        if best:
            text = (f"reads '{x['text']}', which is not a figure as this book prints them (the '{x['stray']}' is no digit, likely a "
                    f"digit the reader did not make out): read as {best}" + (f", {' and '.join(shut)} closes" if shut else
                    (" (or " + " or ".join(x["reads"][1:]) + ")" if len(x["reads"]) > 1 else "")) +
                    "; until it is put right any sum counts it as nothing. Look at the print and fix it, or confirm what is printed")
        else:
            text = (f"reads '{' / '.join(x['text'].split())}', which is not a figure as this book prints them ({numfmt.describe(_fmt)}): a "
                    f"mark misread, a digit dropped, or two figures read into one cell; until it is put right any sum counts it as "
                    f"nothing. Look at the print and fix it, or confirm what is printed")
        iss = el.issue(x["row"], x["col"], text, by, found_by="check:figure",
                       detail={"text": x["text"], "kind": x["kind"], "stray": x["stray"], "reads": x["reads"],
                               "closes": [w for rd, w in closes if rd == best], "read": best})
        raised += bool(iss)
        figured.append(cell)
        say(f"    not a figure at {el.ref}/{x['row']}/{x['col']}: '{x['text']}'" + (f", read as {best}" if best else ", its marks do not group as the book's figures")
            + (f" ({', '.join(shut)} closes)" if shut else "") + ("" if iss else "  (already raised)"))
    if figured:
        say(f"figures: {len(figured)} cells of figure columns that are not figures as this book prints them")
    slug, page = el.ref.slug, el.ref.page
    slipped, slip_keys, slip_live = set(), set(), False
    if st["kind"] == "table":
        # R115: runs of figures a reading put a line or more off their labels, one doubt per run with what showed it
        if not lib.source(slug)["text_layer"] and page not in pdf.ocr_have(slug):
            try:
                pdf.ocr_run(slug, [page])
            except FolioError:
                pass
        try:
            runs = slips.of_element(el, st)
            slip_live = pdf.page_words(slug, page) is not None
        except Exception as e:          # the rough layer missing or unusable: said, not fatal
            runs = []
            say(f"slips: not looked for ({e})")
        slip_keys = {r["key"] for r in runs}
        for run in runs:
            iss = el.issue(run["rows"][0], None, slips.text(st, run), by, found_by="check:slip", detail=slips.detail(run))
            raised += bool(iss)
            slipped |= {(r, c) for r, c, _d, _a in run["figs"]}
            say(f"    slip: {el.ref} {run['rows'][0]}..{run['rows'][-1]} ({', '.join(run['cols'][:4])}) {run['shift']:+d} line(s), "
                f"{run['n']} figures" + ("" if iss else "  (already raised)"))
        say(f"slips: {len(runs)} runs of slipped figures" + (" (dig-a slips " + str(el.ref) + " shows them)" if runs else ""))
    if st["kind"] == "table" and lib.source(slug).get("placement") is False:
        # a book can turn the placement check off where it has been noise (source.json "placement": false, with why in facts)
        say("placement: not checked in this book (source.json placement = false: " + str(lib.source(slug).get("facts", {}).get("placement", {}).get("basis", "")) + ")")
        placed = set()
    elif st["kind"] == "table":
        if not lib.source(slug)["text_layer"] and page not in pdf.ocr_have(slug):
            try:
                pdf.ocr_run(slug, [page])
            except FolioError:
                pass
        label_col = st["columns"][0]["id"]
        measured = pdf.offsets(slug, page, [(r, label_of(st["columns"], c, numfmt.of(slug)), {k: v for k, v in c.items() if k != label_col}) for r, c in st["rows"].items()])
        off, drift = pdf.misplaced(measured)
        off = [m for m in off if (m["row"], m["col"]) not in slipped]      # a figure of a slipped run is that run's doubt
        if drift > 2:
            # a page skewed beyond what a straight fit models: every figure is "off" (Indisch pdf 268: 87 false doubts); say it once
            say(f"placement: figures drift up to {drift} lines from their labels: the page is too skewed to judge single figures; {len(off)} per-figure doubts not raised")
            off = []
        for m in off:
            iss = el.issue(m["row"], m["col"], f"the rough layer finds '{m['value']}' printed about {abs(m['lines_off'])} lines "
                           f"{'below' if m['lines_off'] > 0 else 'above'} this row's label, unlike its neighbours: it may belong to another row",
                           by, found_by="check:place", detail=m)
            raised += bool(iss)
        if drift > 2:
            iss = el.issue(None, None, f"figures sit up to {drift} lines from their rows' labels, steadily down the table: "
                           f"more than a curved page explains, so rows of figures may have slid against the labels", by, found_by="check:place")
            raised += bool(iss)
        say(f"placement: {len(measured)} figures measured against their labels' lines, {len(off)} out of place"
            + (f", figures drift up to {drift} lines from labels" if drift > 0.5 else ""))
        placed = {(m["row"], m["col"]) for m in off} | ({(None, None)} if drift > 2 else set())
    else:
        placed = set()
    shape = checks.shape_odd(st)
    for o in shape:
        iss = el.issue(o["row"], None, checks.shape_text(st, o), by, found_by="check:shape", detail={k: o[k] for k in ("filled", "usual", "block", "cols", "usual_cols")})
        raised += bool(iss)
        say(f"    shape: {el.ref}/{o['row']} has {o['filled']} filled cells, its block usually {o['usual']}" + ("" if iss else "  (already raised)"))
    empty = checks.empty_columns(st)
    for c in empty:
        iss = el.issue(None, c, f"column {c} has no cell filled in any of {len(st['rows'])} lines while other columns do: "
                       f"the reader may have dropped it (a legitimately blank column is settled with dig-a confirm)", by, found_by="check:shape")
        raised += bool(iss)
        say(f"    shape: column {c} is empty in every line" + ("" if iss else "  (already raised)"))
    ragged = el.reading(st["base"])["method"].get("ragged_rows") or {}
    declared = el.reading(st["base"])["method"].get("columns_declared") or 0
    cols_ids = [c["id"] for c in st["columns"]]
    for rid, n in ragged.items():
        # the reader gave this row fewer cells than the columns it named: the cells it lacks are blank only because the table was padded
        if rid in st["rows"] and 0 < n < declared and not any((st["rows"][rid].get(c) or "").strip() for c in cols_ids[n:]):
            iss = el.issue(rid, None, f"the reader gave this row {n} cells for {declared} columns and the rest was padded with blanks: a cell "
                           f"(often the last) may have been dropped; look at the page and fix or confirm", by, found_by="check:shape")
            raised += bool(iss)
            say(f"    shape: {el.ref}/{rid} was read with {n} of {declared} cells" + ("" if iss else "  (already raised)"))
            shape = shape + [{"row": rid}]
    gaps = checks.periodic_gaps(st)
    for g in gaps:
        iss = el.issue(None, g["col"], f"column {g['col']} is empty in every {g['every']}{'nd' if g['every'] == 2 else 'rd' if g['every'] == 3 else 'th'} line "
                       f"({len(g['rows'])} of {g['of']} lines: {', '.join(g['rows'][:6])}{' …' if len(g['rows']) > 6 else ''}) and filled in the lines between: "
                       f"the last cell of one kind of line may have been dropped (a legitimately blank cell is settled with dig-a confirm)", by, found_by="check:shape")
        raised += bool(iss)
        say(f"    shape: column {g['col']} is empty in every {g['every']} lines ({len(g['rows'])} lines)" + ("" if iss else "  (already raised)"))
    merged = [m for m in checks.merged_columns(st) if not m["kept"]] if st["kind"] == "table" else []
    for m in merged:
        iss = el.issue(None, m["col"], merged_column_text(el, m), by, found_by="check:columns", detail={k: m[k] for k in ("lines", "filled", "k")})
        raised += bool(iss)
        say(f"    columns: {m['col']} holds {m['k']} figures set apart by space in {m['lines']} of {m['filled']} lines: likely a merged column"
            + ("" if iss else "  (already raised)"))
    say(f"shape: {len(shape)} lines with an unusual count of filled cells, {len(empty)} columns empty throughout, {len(gaps)} columns empty in a regular pattern of lines"
        + (f", {len(merged)} columns that hold several figures a cell" if merged else ""))
    placed = placed | {(o["row"], None) for o in shape} | {(None, c) for c in empty} | {(None, g["col"]) for g in gaps}
    # a yield that does not add raises no doubt, and does not close one either: it is no sum (checks.rate_column)
    still = {(b["row"], b["col"]) for r in rels for b in r["bad"] + (r.get("rate") or [])} | placed | set(figured)
    pin_keys, pin_live = _check_pin(el, st, by, say)
    raised += pin_keys[1]
    now = el.state()
    for i in el.open_issues():
        if held_by_restoring(now, i):
            # the cell is restored by this doubt's value and claim (R82): a sum that holds now holds with that value, not with the print
            if i["found_by"].startswith("check:"):
                say(f"kept {i['id']} on {i['row']}/{i['col']}: restored to {i['use']} by a claim dig-a checks; the sum holds with that value")
            continue
        if i["found_by"] == "check:typed":
            continue            # R111: a typed figure the readers do not confirm is no arithmetic: a sum that holds does not settle it
        if i["found_by"] == "check:unclaimed":
            if pin_live and (i.get("detail") or {}).get("key") not in pin_keys[0]:
                el.resolve(i["id"], "closes now", by, note="the line is held by a settled cell now, or no longer printed there")
                say(f"settled {i['id']}: that printed line is held now")
            continue
        if i["found_by"] == "check:slip":
            # a slipped run is one doubt by its key (lines, shift): it closes when the page no longer shows that run
            if slip_live and (i.get("detail") or {}).get("key") not in slip_keys:
                el.resolve(i["id"], "closes now", by, note=f"at v{el.version()} the page shows no such run of slipped figures")
                say(f"settled {i['id']}: that run of slipped figures is gone")
            continue
        if i["found_by"] == "check:pin":
            if pin_live and (i.get("row"), i.get("col")) not in pin_keys[2]:
                nz = pin_keys[3].get((i.get("row"), i.get("col")))
                el.resolve(i["id"], "closes now", by, note=(f"at v{el.version()} the word the engines read there cannot be the printed figure: {_noise_say(nz)}" if nz else
                                                            f"at v{el.version()} a word at the slot confirms the value, or the pin changed"))
            continue
        if i["found_by"].startswith("check:") and (i.get("row"), i.get("col")) not in still:
            el.resolve(i["id"], "closes now", by, note=f"at v{el.version()} the arithmetic that raised this holds")
            say(f"settled {i['id']} on {i['row']}/{i['col']}: the relation closes now")
    if not rels:
        say("no sum relations found in this table: nothing was checked")
    say(f"{raised} issues raised. Arithmetic says where to look, not what to write: dig-a view the cells, then dig-a fix or dig-a confirm")


def _noise_say(c: dict) -> str:
    """An ocr_noise cell (R49) in words: only OCR noise in the slot, the word and why it cannot be the figure."""
    return f"only OCR noise there ({c.get('token')!r}: " + "; ".join(pin.NOISE_WHY.get(w, w) for w in c.get("noise") or []) + ")"


def _check_pin(el: Element, st: dict, by: str, say):
    """check:pin and check:unclaimed from the element's sidecar (dig-a pin). Returns ((line keys, raised, pin doubt cells), live): live is false
    without a current sidecar, so doubts raised from an earlier pin are left alone."""
    side = pin.load(el, st)
    blank = [i for i in el.open_issues() if i.get("row") and i.get("col") and not (st["rows"].get(i["row"], {}).get(i["col"]) or "").strip()]
    for i in blank:
        say(f"    blank: {i['id']} ({i['found_by']}) sits on {el.ref}/{i['row']}/{i['col']}, which is empty: filed on the wrong row? '{i['reason'][:90]}'")
    if blank:
        say(f"blank cells carrying a doubt: {len(blank)}")
    if side is None:
        return (set(), 0, set(), {}), False
    if side["stale"]:
        say(f"pin: stale (the element changed since it was pinned): dig-a pin {el.ref} again; no pin doubts raised or closed")
        return (set(), 0, set(), {}), False
    raised, keys, cells = 0, set(), set()
    eng2 = len(side.get("engines", [])) >= 2
    heads = {r for r, v in (st.get("roles") or {}).items() if v.get("role") == "head"}
    un = [c for c in pin.untraced(side) if c["row"] not in heads]      # a head line prints column heads, not figures of the table
    for c in un:
        agree = c["status"] == "differs" and eng2 and len(c.get("engines", [])) >= 2
        noink = c["status"] == "no_token" and c.get("ink") == "none" and c.get("placed")
        v = st["rows"][c["row"]].get(c["col"])
        say(f"    untraced: {el.ref}/{c['row']}/{c['col']} settled {v!r}: " + (_noise_say(c) if c["status"] == "ocr_noise" else f"the page has {c['token']!r} there" if c.get("token") else "no word at the slot")
            + (f" (both engines agree)" if agree else "") + (" and no ink in the slot" if noink else ""))
        if agree or noink:
            cells.add((c["row"], c["col"]))
            iss = el.issue(c["row"], c["col"], (f"two engines read {c['token']!r} where {v!r} is settled" if agree else f"nothing is printed in the slot where {v!r} is settled")
                           + ": the value may belong to another row or column, or not be printed here (a box is a place to look, not proof)",
                           by, found_by="check:pin", detail={"token": c.get("token"), "ink": c.get("ink"), "box": c["box"]})
            raised += bool(iss)
    cnt = side["counts"]
    say(f"pin v{side['version']}: {cnt['figures']} figures, {cnt['boxed']} traced ({cnt['share']:.1%}), {len(un)} untraced" if cnt["share"] is not None else "pin: no figures")
    ucl = side.get("unclaimed", {}).get("lines", [])
    for l in ucl:
        if l.get("weak"):
            continue
        keys.add(l["key"])
        say(f"    unclaimed: y {l['y']:.0f}‰ after {l['after'] or 'the first row'}: {l['text'][:100]}")
        iss = el.issue(l["after"], None, f"printed in this table's region but held by no cell (after {l['after'] or 'the top'}): '{l['text'][:100]}'" + (f" ({l['why']})" if l.get("why") else "") + ". A skipped row? "
                       f"dig-a view {el.ref} --cells shows it; add the row or say why it is not one", by, found_by="check:unclaimed",
                       detail={"key": l["key"], "y": l["y"], "boxes": l["boxes"], "text": l["text"]})
        raised += bool(iss)
    say(f"unclaimed: {len(keys)} printed lines with figures held by no cell ({sum(1 for l in ucl if l.get('weak'))} weaker ones with one figure not raised)")
    return (keys, raised, cells, {(c["row"], c["col"]): c for c in side["cells"] if c["status"] == "ocr_noise"}), True


def _evidence(el: Element, st: dict, row: str, col: str, box) -> dict | None:
    where = {"box": box, "how": "the box given"} if box else _where(el, st, row, col)
    if not where:
        return None
    # a name of this call's own: several agents fixing cells of one book at once took each other's crop (fao-crops-1952 c005, c006)
    tmp = pdf.render(lib.blob(el.ref.slug), el.ref.page, lib.cache_dir(el.ref.slug) / f"_evidence-{os.getpid()}-{uuid.uuid4().hex[:8]}.png",
                     300, where["box"])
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
    reason = facts.short(a.reason, "--reason")
    # R114: what backs the correction, as fields, checked with the new figure in place before anything is written
    fact = facts.build(el, st, ref.row, ref.col, "held" if "?" in a.to else "corrected", a.to, facts.spec_of(a),
                       overrides={(ref.row, ref.col): a.to})
    if fact:
        fact["printed"] = a.seen
    ev = el.correct(ref.row, ref.col, a.to, by, reason, a.seen, _evidence(el, st, ref.row, ref.col, _box(a)), a.expect, fact=fact)
    if ev.get("marking_only"):        # c053: the value stands, its printed formatting is what changed
        say(f"{el.ref}/{ref.row}/{ref.col}: the value '{a.to}' stands; marked '{ev.get('marked_before') or '(none)'}' -> '{ev.get('marked') or '(none: printed plain)'}'  "
            f"(now v{el.version()})" + (f"   crop kept: {el.dir / ev['evidence']['crop']}" if ev.get("evidence") else ""))
        return
    say(f"{el.ref}/{ref.row}/{ref.col}: '{ev['before']}' -> '{a.to}'  (now v{el.version()})",
        f"  seen: {a.seen}" + (f"   crop kept: {el.dir / ev['evidence']['crop']}" if ev.get("evidence") else "   (no crop: place unknown; pass --box)"))
    # R85: changed against what every reading of the page has, and no sum backs the change: the change stands, and a doubt says so
    over = explain.overruled(el, st, el.state(), ref.row, ref.col, ev["before"], a.to, numfmt.of(el.ref.slug), lib.source(el.ref.slug).get("sum_tolerance")) if "?" not in a.to else None
    if over and over["supports"]:
        say(f"  the page's {over['readings']} readings all have '{ev['before']}'; the change is backed by arithmetic: with '{a.to}' " + ", ".join(over["supports"]) + " closes")
    elif over:
        text = (f"changed to '{a.to}' on one look where the page's {over['readings']} readings all have '{ev['before']}', and no sum of the table decides between them"
                + (f"; with '{a.to}' " + ", ".join(over["breaks"]) + " no longer closes" if over["breaks"] else "")
                + f". What was seen: {a.seen}. Look at the print: '{a.to}' or '{ev['before']}'.")
        iss = el.issue(ref.row, ref.col, text, "dig-a fix", found_by="disagreement:overruled", detail=over)
        if iss:
            el.decide(iss["id"], f"'{a.to}' meanwhile (the look that changed it); the readings' '{ev['before']}' is the other candidate", "dig-a fix", use=a.to)
        say(f"  the page's {over['readings']} readings all have '{ev['before']}' and no sum backs '{a.to}': a doubt is left for a person"
            + (f" ({iss['id']})" if iss else "") + ". A sum that closes only with it would settle it (dig-a decide --settled-by).")


def cmd_hold(a):
    """An illegible figure in one call: fix the cell to the held form (with ?), keep a doubt open on it, and say what to use meanwhile."""
    ref = Ref.parse(a.ref).need("page", "element", "row", "col")
    spec = facts.spec_of(a)
    if not (a.decision or spec):
        raise FolioError(f"say what you decided: the fields (R114: {facts.HOW}) and/or --decision \"a few words\"")
    facts.short(a.decision, "--decision")
    facts.short(a.reason, "--reason")
    reason = a.reason or a.decision or "held: the print does not show every digit"
    why, evidence = _codes_of(a)          # R45: both are required for a held digit; refused before anything is written
    if not why or not evidence:
        raise FolioError(f"a held digit says why it is held (--why) and what --use rests on (--evidence; 'no-support' when nothing does). "
                         f"--why: {reasons.listing('why')}. --evidence: {reasons.listing('evidence')}")
    el = Element(ref).must_exist()
    _cites_of(el, a)          # R52: a bad --cites target is refused before anything is written
    _waits_of(el, a)          # R110: and a bad --waits-on place
    now = el.state()["rows"].get(ref.row, {}).get(ref.col)
    if a.to is None and not (now and "?" in now):
        raise FolioError(f"{el.ref}/{ref.row}/{ref.col} reads '{now}': give --to with the held form, e.g. \"7?6\"")
    if a.to is None or a.to == now:
        # a cell already typed with '?' (French p111): nothing to change, only the doubt and the decision are missing
        say(f"{el.ref}/{ref.row}/{ref.col}: already held as '{now}'; left as it is")
    else:
        cmd_fix(argparse.Namespace(ref=a.ref, to=a.to, seen=a.seen, reason=reason, expect=a.expect, box=a.box, by=a.by))
    el = Element(ref)
    if not [i for i in el.open_issues(ref.row, ref.col) if i.get("col") == ref.col]:     # the cell's own, not its line's (censo c015)
        cmd_flag(argparse.Namespace(ref=a.ref, reason=reason, found_by="reader", by=a.by, why=a.why, evidence=a.evidence))
    cmd_decide(argparse.Namespace(ref=a.ref, decision=a.decision, use=a.use, issue=None, by=a.by, why=a.why, evidence=a.evidence,
                                  cites=getattr(a, "cites", None), waits_on=getattr(a, "waits_on", None), act="held",
                                  **{k: getattr(a, k, None) for k in FACT_ARGS}))


def cmd_amend(a):
    """Many cells corrected from one look: the content as CSV (dig-a show --csv),
    edited to what the page shows, is applied cell by cell. For moving a slid
    block or fixing a run of cells. Rows cannot be added or removed this way:
    for that, `dig-a import` the corrected table as a reading and `dig-a adopt` it."""
    import csv as _csv
    el, by = Element(Ref.parse(a.ref)).must_exist(), lib.who(a.by)
    st = el.state()
    with open(a.csv, newline="", encoding="utf-8-sig") as f:
        rows = list(_csv.DictReader(f))
    key = "row" if rows and "row" in rows[0] else "_ref"
    changes = []
    for r in rows:
        rid = r[key].rsplit("/", 1)[-1]
        if rid not in st["rows"]:
            raise FolioError(f"{a.csv} has a row '{rid}' that {el.ref} does not: rows cannot be added by amend (import and adopt instead)")
        changes += [(rid, c, v) for c, v in r.items() if c != key and c in st["rows"][rid] and v != st["rows"][rid][c]]
    if not changes:
        say("nothing differs from the content")
        return
    if len(changes) >= 3:           # R115: many figures moved at once answer a diagnosis
        _answers(a, el, f"dig-a amend ({len(changes)} cells)")
    evidence = None
    if a.box:
        first = changes[0]
        evidence = _evidence(el, st, first[0], first[1], _box(a))     # one crop stands for the whole amendment
    for rid, c, v in changes:
        el.correct(rid, c, v, by, a.reason, a.seen, evidence, st["rows"][rid][c])
    say(f"{el.ref}: {len(changes)} cells corrected from {a.csv} (now v{el.version()})" + ("" if evidence else "   (no crop kept: pass --box)"))


def split_cells(el: Element, st: dict, col: str, k: int, by_words: bool = False, short: str | None = None) -> tuple[dict, list[str]]:
    """How each cell of a merged column is set out in k columns: {row: [k values]} and the rows it cannot decide. A cell's figures
    (pin.figures_of: set apart by space) are its values in order. A cell of k figures fills the k columns. A cell of fewer: --by-words,
    each figure goes under the column its word on the page stands in (the x-centres from the lines that print k figures); else
    `short` 'right' or 'left' says where they stand; else the row is not decided. Values are the settled figures, never the OCR's text."""
    out, bad = {}, []
    centres, wordsof = None, {}
    if by_words:
        side = pin.load(el, st)
        toks = pin.merge_runs(words._split(words.tokens(el.ref.slug, el.ref.page) or []))
        if side is None or not toks:
            raise FolioError(f"--by-words needs the page's words and a pin of {el.ref}: dig-a pin {el.ref}")
        for c in side["cells"]:
            if c["col"] != col or not c.get("box") or c.get("how") not in ("token", "crop", "agent"):
                continue
            b = c["box"]
            ws = sorted((t for t in toks if t.get("ds") and b[0] - 2 <= pin.xc(t) <= b[2] + 2 and b[1] - 1 <= pin.yc(t) <= b[3] + 1),
                        key=lambda t: t["box"][0])
            wordsof[c["row"]] = ws
        full = [ws for r, ws in wordsof.items() if len(ws) == k and len(pin.figures_of(st["rows"][r].get(col) or "")) == k]
        if len(full) >= 2:
            centres = [sorted(pin.xc(ws[i]) for ws in full)[len(full) // 2] for i in range(k)]
    for rid, cells in st["rows"].items():
        v = str(cells.get(col) or "").strip()
        figs = pin.figures_of(v) if v else []
        if not figs:
            out[rid] = [""] * k
        elif len(figs) == k:
            out[rid] = list(figs)
        elif len(figs) > k:
            bad.append(f"{rid} '{v}': {len(figs)} figures for {k} columns")
        elif centres and len(wordsof.get(rid) or []) == len(figs):
            slots = [""] * k
            for f, t in zip(figs, wordsof[rid]):
                j = min(range(k), key=lambda i: abs(centres[i] - pin.xc(t)))
                if slots[j]:
                    bad.append(f"{rid} '{v}': two figures under one column")
                    break
                slots[j] = f
            else:
                out[rid] = slots
        elif short in ("right", "left"):
            pad = [""] * (k - len(figs))
            out[rid] = pad + list(figs) if short == "right" else list(figs) + pad
        else:
            bad.append(f"{rid} '{v}': {len(figs)} figures for {k} columns (--by-words to place them by the page's words, or --short right|left)")
    return out, bad


def merged_column_text(el: Element, m: dict) -> str:
    """The doubt, `structure` line and hand-in refusal for a column whose cells hold several figures (checks.merged_columns)."""
    ids = ",".join(f"{m['col']}_{i + 1}" for i in range(m["k"]))
    return (f"column {m['col']} holds {m['k']} figures set apart by space in {m['lines']} of its {m['filled']} lines: printed without rules "
            f"between them, they are likely {m['k']} columns read as one. Look at the page: separate columns: dig-a split-column {el.ref} "
            f"{m['col']} --into {ids} --seen \"…\" (--header \"^1 TEXT = {m['col']}_1..{m['col']}_{m['k']}\" for the head over them); a block "
            f"printed with its own lines: read it as its own element, then --moved-to; one printed column: --keep-as-one --reason \"…\"")


def cmd_split_column(a):
    """A column printed without rules, read as one (cells '1 4.1 4.0 3.9'), set out in the columns it is printed in: one `split_column`
    event (the correction, with --seen and the old cells), never a hand edit. --header records the printed head over the new columns
    ('^1 P.P. = idx..c'). --keep-as-one: the column is one printed column whose cells hold several figures (a recorded decision, with
    --reason): checks raise nothing on it. --moved-to REF2: the column is printed as a block of its own, read as element REF2 (its lines
    are not this table's lines): it leaves this table."""
    el = Element(Ref.parse(a.ref).need("page", "element")).must_exist()
    st = el.state()
    ids = [c["id"] for c in st["columns"]]
    if a.col not in ids:
        raise FolioError(f"{el.ref} has no column {a.col}: {', '.join(ids)}")
    if a.col == ids[0]:
        raise FolioError(f"{a.col} is the label column")
    by = lib.who(a.by)
    if a.keep_as_one:
        if not a.reason:
            raise FolioError("--keep-as-one needs --reason: why these cells are one printed column (what the page shows)")
        el._append("keep_column", by, col=a.col, reason=a.reason, seen=a.seen)
        say(f"{el.ref}: column {a.col} kept as one printed column ({a.reason}); checks raise no merged-column doubt on it")
        return
    if not a.seen:
        raise FolioError("--seen: what the page shows (e.g. 'three columns of figures under P.P., no rules between them')")
    if a.moved_to:
        other = Element(Ref.parse(a.moved_to).need("page", "element"))
        if not other.exists():
            raise FolioError(f"{a.moved_to} does not exist: read the block as its own element first (dig-a read … --box …, or import --lines)")
        before = {r: c.get(a.col) for r, c in st["rows"].items() if c.get(a.col)}
        el._append("split_column", by, col=a.col, into=[], cells={}, before=before, moved_to=a.moved_to, seen=a.seen,
                   reason=a.reason or f"printed as a block of its own, held by {a.moved_to}")
        say(f"{el.ref}: column {a.col} leaves this table ({len(before)} cells): it is held by {a.moved_to}; now v{el.version()}")
        return
    new = [x.strip() for x in (a.into or "").split(",") if x.strip()]
    if len(new) < 2 or len(set(new)) != len(new):
        raise FolioError("--into a,b,c: two or more new column ids, all different")
    clash = [n for n in new if n in ids and n != a.col]
    if clash:
        raise FolioError(f"{el.ref} has columns {', '.join(clash)} already")
    names = [x.strip() for x in a.names.split(",")] if a.names else new
    if len(names) != len(new):
        raise FolioError(f"--names gives {len(names)} names for {len(new)} columns")
    cells, bad = split_cells(el, st, a.col, len(new), by_words=a.by_words, short=a.short)
    if bad:
        raise FolioError(f"{len(bad)} lines cannot be set out in {len(new)} columns; nothing written:\n  " + "\n  ".join(bad[:20]))
    head = None
    if a.header:
        cols_after = st["columns"][:ids.index(a.col)] + [{"id": n, "name": m} for n, m in zip(new, names)] + st["columns"][ids.index(a.col) + 1:]
        head = [structure.parse_header_line(h, cols_after) for h in a.header]
    before = {r: c.get(a.col) for r, c in st["rows"].items() if c.get(a.col)}
    el._append("split_column", by, col=a.col, into=new, names=names, cells=cells, before=before, seen=a.seen,
               method="by-words" if a.by_words else "by-space", reason=a.reason or "figures set apart by space, printed in separate columns")
    for h in head or []:
        el.header_cell(h, by, reason=f"split-column {a.col}: {a.seen}")
    say(f"{el.ref}: column {a.col} set out in {', '.join(new)} ({sum(1 for v in cells.values() if any(v))} lines)"
        + (f"; {len(head)} header cells" if head else "") + f"; now v{el.version()}. dig-a pin {el.ref} boxes the new cells")


def cmd_rename_column(a):
    """Give a column the right name (hectares stored as prod_*). Logged; earlier history follows the new name.
    `--map old=new,old=new` renames several in one call (all checked first, then all done)."""
    el = Element(Ref.parse(a.ref).need("page", "element")).must_exist()
    if a.map:
        pairs = [tuple(x.strip() for x in p.split("=", 1)) for p in a.map.split(",") if p.strip()]
        if any(len(p) != 2 or not p[1] for p in pairs):
            raise FolioError("--map takes old=new,old=new")
    elif a.old and a.new:
        pairs = [(a.old, a.new)]
    else:
        raise FolioError("rename-column REF OLD NEW, or REF --map old=new,old=new")
    ids = [c["id"] for c in el.state()["columns"]]
    after = list(ids)
    for old, new in pairs:      # checked as a whole so a bad pair leaves nothing half done
        if old not in after:
            raise FolioError(f"{el.ref} has no column {old}: {', '.join(ids)}")
        if new == old:
            raise FolioError(f"{old} is renamed to itself: nothing to do (a slip in the map? {a.map or ''})".strip())
        if new in after and new != old:
            raise FolioError(f"{el.ref} has a column {new} already")
        after[after.index(old)] = new
    for old, new in pairs:
        el._append("rename", lib.who(a.by), old=old, new=new, reason=a.reason)
        say(f"{el.ref}: column {old} is now {new} ({a.reason})")


def cmd_drop(a):
    """Take out a row that is not a printed row (invented, a footnote line read as a row, a duplicate). Kept in the log."""
    ref = Ref.parse(a.ref).need("page", "element", "row")
    el = Element(ref).must_exist()
    st = el.state()
    ids = list(st["rows"])
    if ref.row not in st["rows"]:
        raise FolioError(f"{el.ref} has no row {ref.row}")
    rows = [ref.row]
    if a.through:           # a run of rows in one call (Mulhall: a fragment of 12 rows took 12 calls)
        if a.through not in st["rows"] or ids.index(a.through) < ids.index(ref.row):
            raise FolioError(f"--through takes a row of {el.ref} at or after {ref.row}")
        rows = ids[ids.index(ref.row):ids.index(a.through) + 1]
    for r in rows:
        el._append("drop", lib.who(a.by), row=r, before=st["rows"][r], reason=a.reason, seen=a.seen)
        for i in el.open_issues(r):
            el.resolve(i["id"], "superseded", lib.who(a.by), note=f"row {r} dropped: {a.reason}")
    say(f"{ref}: {len(rows)} row{'s' if len(rows) > 1 else ''} dropped ({a.reason}); now v{el.version()}")


def cmd_confirm(a):
    ref = Ref.parse(a.ref).need("page", "element")
    el, by = Element(ref).must_exist(), lib.who(a.by)
    cites = _cites_of(el, a)
    a.note = facts.short(a.note, "--note")
    if getattr(a, "resettle", False):
        return _resettle(el, ref, a, by, cites)
    issues = el.open_issues(ref.row, ref.col) if ref.row else [i for i in el.open_issues() if not i.get("row")]
    if a.issue:
        issues = [i for i in el.open_issues() if i["id"] == a.issue]
    if a.rows:      # every doubt on a run of rows, settled from one look at that part of the page
        ids = list(el.state()["rows"])
        lo, _, hi = a.rows.partition(":")
        if lo not in ids or (hi or lo) not in ids:
            raise FolioError(f"--rows takes row ids as shown by dig-a show, e.g. {ids[0]}:{ids[min(2, len(ids) - 1)]}")
        span = set(ids[ids.index(lo):ids.index(hi or lo) + 1])
        issues = [i for i in el.open_issues() if i.get("row") in span]
        kept = [i for i in issues if i.get("decision")]      # a held digit or a decided doubt waits for a person: not settled in bulk
        issues = [i for i in issues if not i.get("decision")]
        if kept:
            say(f"  left open ({len(kept)} with a decision, e.g. held '?' digits): {', '.join(i['id'] for i in kept)}; settle one with --issue")
    if not issues and a.outcome == "misprint kept" and ref.row and ref.col:
        # a misprint found without a doubt being raised first: record both, so it shows in the cell's history
        if not getattr(a, "why", None):
            raise FolioError(f"a misprint kept says what kind with --why (R45; 'misprint' alone when nothing more fits): {reasons.listing('why')}")
        issues = [el.issue(ref.row, ref.col, a.note or "the book misprints this figure", by, found_by="reader", why=reasons.parse("why", a.why), cites=cites)]
    if not issues and a.outcome == "as printed" and ref.row and ref.col and not a.issue and not a.rows and not getattr(a, "no_doubt", False):
        # said outright, so that a doubt meant on a row whose id moved (an import, an adopt) is not answered on the wrong cell
        raise FolioError(f"no open issue on {ref}" + ("; open on this element: " + "; ".join(f"{i['id']} on {i.get('row')}/{i.get('col')}" for i in el.open_issues()[:12]) + " (name one with --issue)" if el.open_issues() else "")
                         + ". To record that this figure, which has no doubt, was checked against the print: add --no-doubt")
    if not issues and a.outcome == "as printed" and ref.row and ref.col and not a.issue and not a.rows:
        # c010: a figure with no doubt checked against the print (one the OCR reads otherwise): the check is recorded, no doubt is made up
        why, evidence = _codes_of(a)
        if "other" in why + evidence and not a.note:
            raise FolioError("--why/--evidence other needs --note saying it")
        st = el.state()
        fact = facts.build(el, st, ref.row, ref.col, "checked", (st["rows"].get(ref.row) or {}).get(ref.col), facts.spec_of(a))
        ev = el.check_cell(ref.row, ref.col, by, a.seen, note=a.note, why=why, evidence=evidence, cites=cites, fact=fact)
        say(f"checked {ref} against the print: as printed — '{ev['value']}' stands (no doubt was open)   [seen: {a.seen}]"
            + (f"   cites: {_cites_say(cites)}" if cites else ""))
        opn = el.open_issues()
        if opn:         # the doubt meant may be on another row (row ids move when an element is re-imported or adopted)
            say(f"  note: {len(opn)} doubts are open on this element; to settle one, name it with --issue: "
                + "; ".join(f"{i['id']} on {i.get('row')}/{i.get('col')} ({i['found_by']})" for i in opn[:12]) + (" …" if len(opn) > 12 else ""))
        return
    if not issues:
        opn = el.open_issues()
        near = "; ".join(f"{i['id']} on {i.get('row')}/{i.get('col')} ({i['found_by']})" for i in opn[:12])
        raise FolioError(f"no open issue on {ref}" + (f". Open on this element ({len(opn)}), settle one by id with --issue: {near}"
                         + (" …" if len(opn) > 12 else "") + ". Row ids move when an element is re-imported or adopted." if opn else
                         ": the element has none open"))
    why, evidence = _codes_of(a)
    if a.outcome == "misprint kept" and not why and any(not i.get("why") for i in issues):
        raise FolioError(f"a misprint kept says what kind with --why (R45; 'misprint' alone when nothing more fits): {reasons.listing('why')}")
    if "other" in why + evidence and not a.note:
        raise FolioError("--why/--evidence other needs --note saying it")
    spec, st = facts.spec_of(a), el.state()
    made = {i["id"]: facts.build(el, st, i.get("row"), i.get("col"), "kept", (st["rows"].get(i.get("row")) or {}).get(i.get("col"))
                                 if i.get("row") and i.get("col") else None, spec) for i in issues}      # R114: all checked before any is written
    for i in issues:
        el.resolve(i["id"], a.outcome, by, note=a.note, seen=a.seen, why=why, evidence=evidence, cites=cites, fact=made[i["id"]])
        say(f"settled {i['id']} on {ref}: {a.outcome} — the value stands   [seen: {a.seen}]" + (f"   cites: {_cites_say(cites)}" if cites else ""))


def _cites_say(cites: list) -> str:
    return "; ".join(f"{c['kind']} {c.get('mark') and '(' + c['mark'] + ') ' or ''}{c['ref'].split('/', 1)[1]}"
                     + (f"/{c['row']}" if c.get("row") else "") + (f"/{c['col']}" if c.get("col") else "")
                     + (f" '{c.get('text')}'" if c["kind"] == "header" else "") for c in cites)


def _resettle(el, ref, a, by, cites):
    """R52: a closed doubt settled again with a new outcome and why (--note): 'misprint kept' -> 'not an error, footnote (1)'. The earlier
    settlement stays in the history."""
    if not a.issue:
        closed = [i for i in el.state()["issues"].values() if not i["open"] and i.get("row") == ref.row and (not ref.col or i.get("col") == ref.col)
                  and i.get("outcome") not in ("superseded", "adopted", "closes now", "corrected")]
        raise FolioError("--resettle settles one closed doubt again: name it with --issue" + (
            f" ({', '.join(i['id'] + ' ' + str(i.get('outcome')) for i in closed[:8])})" if closed else ""))
    if not a.note:
        raise FolioError("--resettle needs --note: why the understanding changed (what the print says, e.g. the footnote)")
    why, evidence = _codes_of(a)
    if "other" in why + evidence and not a.note:
        raise FolioError("--why/--evidence other needs --note saying it")
    if a.outcome == "misprint kept" and not why and not (el.state()["issues"].get(a.issue) or {}).get("why"):
        raise FolioError(f"a misprint kept says what kind with --why (R45): {reasons.listing('why')}")
    st = el.state()
    iss = st["issues"].get(a.issue) or {}
    fact = facts.build(el, st, iss.get("row"), iss.get("col"), "kept", (st["rows"].get(iss.get("row")) or {}).get(iss.get("col"))
                       if iss.get("row") and iss.get("col") else None, facts.spec_of(a))
    ev = el.resettle(a.issue, a.outcome, by, a.note, seen=a.seen, why=why, evidence=evidence, cites=cites, fact=fact)
    say(f"resettled {a.issue} on {el.ref}: {(ev.get('before') or {}).get('outcome')} -> {a.outcome}   [seen: {a.seen}]"
        + (f"   cites: {_cites_say(cites)}" if cites else "") + "  (the earlier settlement stays in the history)")


def cmd_decide(a):
    """A working decision on an open doubt: what to use until someone looks, and why. The printed
    value stays in the content; the doubt stays open for a person; exports can carry both."""
    ref = Ref.parse(a.ref).need("page", "element")
    el, by = Element(ref).must_exist(), lib.who(a.by)
    spec = facts.spec_of(a)
    if not (a.decision or spec or getattr(a, "settled_by", None)):
        raise FolioError(f"say what you decided: the fields (R114: {facts.HOW}) and/or --decision \"a few words\"")
    a.decision = facts.short(a.decision, "--decision")
    # a cell's decision goes on the cell's own doubts: a doubt on its line (col None) is about the line, and a value to use for one
    # cell put on it was misread as the line's (censo-ejidal c015, c018: hold on such a cell put its suggestion on the row's doubt)
    cell = bool(ref.row and ref.col)
    issues = [i for i in el.open_issues() if (a.issue and i["id"] == a.issue) or
              (not a.issue and i.get("row") == ref.row and (ref.col is None or i.get("col") == ref.col or (not cell and i.get("col") is None)))]
    if not issues:      # nothing open: attach the suggestion to the cell's latest doubt, settled or not
        past = [i for i in el.state()["issues"].values() if i.get("row") == ref.row and i.get("col") == ref.col]
        issues = past[-1:]
    raise_own = False
    if getattr(a, "settled_by", None) and cell:
        # R82: a restoration decides the cell's own open doubts, not its line's, its total's or a settled one; with none, the decision
        # raises the cell's own doubt (found by the decide, the claims its reason) once every claim holds: flag-then-decide in one step
        issues = [i for i in issues if i["open"] and i.get("row") == ref.row and i.get("col") == ref.col]
    elif not issues and cell:
        # censo-ejidal c018, mappas c062: a damaged cell no check doubted needed a dig-a flag before every decide. The decision raises
        # the cell's own doubt (found by decide, the decision its words) and decides it: flag-then-decide in one step, --why required
        raise_own = True
    elif not issues:
        raise FolioError(f"no doubt was ever raised on {ref}: a decision is on a cell (REF/rNNN/col) or on a doubt (--issue); "
                         "on a whole line raise one first (dig-a flag)")
    why, evidence = _codes_of(a)
    if not why and (any(not i.get("why") for i in issues) or not issues):
        raise FolioError(f"this doubt has no reason code yet: say why with --why (R45): {reasons.listing('why')}"
                         + (f" ({ref} has no open doubt of its own: the decision raises one, and says why)" if raise_own else ""))
    if a.use is not None and not evidence and (any(not i.get("evidence") for i in issues) or not issues):
        raise FolioError(f"--use says what to use: say what it rests on with --evidence (R45; 'no-support' when nothing does): {reasons.listing('evidence')}")
    cites = _cites_of(el, a)
    ws = _waits_of(el, a)
    if ws and getattr(a, "settled_by", None):
        raise FolioError("--waits-on with --settled-by: what the claim settles waits on nothing; a doubt waits only while it is open "
                         "for want of print not read yet")
    # R114: the decision's fields, checked before anything is written (again below with the claims, once they are checked)
    frow, fcol = (ref.row, ref.col) if cell else ((issues[0].get("row"), issues[0].get("col")) if len(issues) == 1 else (None, None))
    st_f = el.state()
    printed_f = str((st_f["rows"].get(frow) or {}).get(fcol) or "") if frow and fcol else None

    def act_of(claims_):
        if getattr(a, "act", None):
            return a.act
        if claims_:
            return "settled"
        val = a.use if a.use is not None else printed_f
        if val is None or "?" in str(val):
            return "held"
        if printed_f is not None and str(val) == printed_f:
            return "kept"
        if printed_f and "?" in printed_f and settles_mod.fits_print(printed_f, str(val), numfmt.of(el.ref.slug)):
            return "settled"
        return "suggested"
    fact = facts.build(el, st_f, frow, fcol, act_of(None), a.use if a.use is not None else printed_f, spec, uses=a.use is not None)
    if raise_own and not a.decision:
        a.decision = facts.say(fact)[:600]
    if raise_own:
        if ref.row not in el.state()["rows"]:
            raise FolioError(f"{el.ref} has no row {ref.row}")
        _can_raise_for_claims(el, ref.row, ref.col)
        iss = el.issue(ref.row, ref.col, a.decision, by, found_by="decide", why=why, evidence=evidence, cites=cites)
        if iss is None:
            raise FolioError(f"{ref}: that doubt is already open")
        line = [i for i in el.open_issues(ref.row) if i.get("col") is None]
        say(f"{iss['id']} on {ref}: raised by this decision (the cell had no doubt of its own"
            + (f"; the line's own doubt {', '.join(i['id'] for i in line)} is left as it is" if line else "") + ")")
        issues = [el.state()["issues"][iss["id"]]]
    claims, also = [], []
    if getattr(a, "with_", None) and not getattr(a, "settled_by", None):
        raise FolioError("--with restores cells together under a sum: claim: give it with --settled-by sum:TOTAL=PART+PART+…")
    if getattr(a, "settled_by", None):          # R82: what other print settles is checked here, and is then no question for a person
        from . import settles
        if a.use is None or not ref.row or not ref.col:
            raise FolioError("--settled-by goes with --use on one cell (REF/rNNN/col): the value the evidence leaves")
        st0 = el.state()
        together = {}                               # cells restored together with this one: {full name: (element, row, col, value)}
        for w in getattr(a, "with_", None) or []:
            cref, eq, val = str(w).partition("=")
            if not eq or not val.strip():
                raise FolioError(f"--with '{w}': give CELL=VALUE, the cell (rNNN/col or pN/part/rNNN/col) and its value to use")
            e_, _s, r_, c_, _t = settles._cell(el, st0, cref.strip())
            together[f"{e_.ref}/{r_}/{c_}"] = (e_, r_, c_, val.strip(), cref.strip())
        named = {c: settles.sum_cells(el, st0, c) for c in a.settled_by}
        # with the cells a named cell takes along: the other column of a quantity printed over two columns (numbers.sub_units)
        inside = {c: settles.sum_cells(el, st0, c, taken=True) for c in a.settled_by}
        for k, (_e, _r, _c, _v, cref) in together.items():
            if not any(k in n for n in inside.values()):
                raise FolioError(f"--with {cref}: the cell is in no sum: claim given; cells restored together are cells of a sum")
        claims = [settles.check(el, st0, ref.row, ref.col, a.use, c,
                                together={t[4]: t[3] for k, t in together.items() if k in inside[c]} or None) for c in a.settled_by]
        # each cell restored together: its own doubts decided with the same sums, each checked from that cell (nothing written before all hold)
        abs_ = lambda full: full.split("/", 1)[1]
        me = f"{el.ref}/{ref.row}/{ref.col}"
        also = []
        for k, (e_, r_, c_, val, cref) in together.items():
            st_ = e_.state()
            its = [i for i in st_["issues"].values() if i["open"] and i.get("row") == r_ and i.get("col") == c_]
            if not its and (not why or not evidence):
                raise FolioError(f"--with {cref}: no open doubt on that cell: the decision raises it, so give --why and --evidence (R45)")
            if not why and any(not i.get("why") for i in its):
                raise FolioError(f"--with {cref}: its doubt has no reason code yet: say why with --why (R45)")
            if not evidence and any(not i.get("evidence") for i in its):
                raise FolioError(f"--with {cref}: say what its value rests on with --evidence (R45)")
            mine = []
            for c in a.settled_by:
                if k not in inside[c]:
                    continue
                cl = "sum:" + abs_(named[c][0]) + "=" + "+".join(abs_(p) for p in named[c][1:])
                tog = {abs_(o): t[3] for o, t in together.items() if o != k and o in inside[c]}
                if me in inside[c]:
                    tog[abs_(me)] = a.use
                mine.append(settles.check(e_, st_, r_, c_, val, cl, together=tog or None))
            also.append((e_, its, val, mine, cref, r_, c_))
    if claims:                      # nothing is written before every cell to raise a doubt on can take one
        for e_, r_, c_ in ([(el, ref.row, ref.col)] if not issues else []) + [(t[0], t[5], t[6]) for t in also if not t[1]]:
            _can_raise_for_claims(e_, r_, c_)
    if claims and not issues:       # every claim holds: the cell's own doubt is raised now, with what settles it as its reason
        issues = [_raise_for_claims(el, ref.row, ref.col, claims, by, why, evidence, cites)]
    for n, (e_, its, val, mine, cref, r_, c_) in enumerate(also):
        if not its:
            also[n] = (e_, [_raise_for_claims(e_, r_, c_, mine, by, why, evidence, cites)], val, mine, cref, r_, c_)
    if claims:
        fact = facts.build(el, el.state(), frow, fcol, act_of(claims), a.use if a.use is not None else printed_f, spec, claims=claims, uses=a.use is not None)
    if not a.decision:            # the fields say it: the words are dig-a's (exports and the review page read them)
        a.decision = facts.say(fact)[:600] if fact else "; ".join(settles_mod.say(c) for c in claims)[:600]
    for i in issues:
        el.decide(i["id"], a.decision, by, a.use, why=why, evidence=evidence, cites=cites, settles=claims or None, fact=fact)
        say(f"{i['id']} on {ref}: decided meanwhile — {a.decision}" + (f"   [use: {a.use}]" if a.use else "")
            + ("   (settled by evidence, checked: " + "; ".join(settles.say(c) for c in claims) + "; not a question for a person)" if claims
               else "   (still open for a person: dig-a review)"))
        if fact:
            say(f"  fact: {facts.say(fact)}")
    _record_waits(el, [i["id"] for i in issues if i.get("open", True)], ws, by, a, a.decision)
    for e_, its, val, mine, cref, _r, _c in also:
        for i in its:
            e_.decide(i["id"], a.decision, by, val, why=why, evidence=evidence, cites=cites, settles=mine)
            say(f"{i['id']} on {e_.ref}/{i['row']}/{i['col']}: restored together — {a.decision}   [use: {val}]   (settled by evidence, checked: "
                + "; ".join(settles.say(c) for c in mine) + "; not a question for a person)")


def _can_raise_for_claims(el: Element, row: str, col: str) -> None:
    """Refuse, before anything is written, a restoration whose cell had a doubt raised by a decision settled as it stands (as printed,
    not an error, misprint kept) with the same value: Element.issue would not raise it again."""
    st = el.state()
    value = (st["rows"].get(row) or {}).get(col)
    for i in st["issues"].values():
        if (not i["open"] and i.get("row") == row and i.get("col") == col and i.get("found_by") == "decide"
                and i.get("outcome") in ("as printed", "not an error", "misprint kept") and i.get("value") == value):
            raise FolioError(f"{el.ref}/{row}/{col}: {i['id']} was settled '{i['outcome']}' with the value as it stands; settle it "
                             f"again (dig-a confirm --issue {i['id']} --resettle) or flag the cell with what changed")


def _raise_for_claims(el: Element, row: str, col: str, claims: list, by: str, why, evidence, cites) -> dict:
    """The cell's own doubt, raised by a decision that restores it (decide --settled-by on a cell with no open doubt of its own):
    the print does not show the figure, and the claims dig-a checked say what does."""
    from . import settles
    iss = el.issue(row, col, "the print does not show this figure in full; restored from evidence: " + "; ".join(settles.say(c) for c in claims),
                   by, found_by="decide", why=why, evidence=evidence, cites=cites)
    if iss is None:         # the same doubt was settled before with the value as it stands (_can_raise_for_claims refuses it first)
        raise FolioError(f"{el.ref}/{row}/{col}: this doubt was settled before with the value as it stands; settle it again "
                         f"(dig-a confirm --resettle) or flag the cell with what changed")
    say(f"{iss['id']} on {el.ref}/{row}/{col}: raised by this decision (the cell had no open doubt of its own)")
    return el.state()["issues"][iss["id"]]


def cmd_retire(a):
    """Take an element out of use (a trial reading, an element made by mistake). Nothing is deleted: its log stays,
    and every listing, check and export skips it."""
    ref = Ref.parse(a.ref)
    if not getattr(a, "dry_run", False) and not (a.reason or "").strip():
        raise FolioError("--reason \"why it goes out of use\" (or --dry-run: what would go with it, nothing done)")
    if a.reading:
        el = Element(ref).must_exist()
        rd = el.reading(a.reading)
        if rd["id"] == el.state()["base"]:
            raise FolioError(f"{a.reading} is the base of {el.ref}: adopt another reading first")
        if getattr(a, "dry_run", False):        # Mulhall c124: --dry-run did nothing of the kind with --reading or --undo
            say(f"{el.ref}: reading {rd['id']} would be " + ("back in use" if a.undo else "retired") + ". Nothing done.")
            return
        el._append("unretire_reading" if a.undo else "retire_reading", lib.who(a.by), reading=rd["id"], reason=a.reason)
        say(f"{el.ref}: reading {rd['id']} " + ("back in use" if a.undo else "retired: recompare, vote and readings leave it out") + f" ({a.reason})")
        return
    if ref.element and not ref.row and not Element(ref).exists():
        # `retire slug/pN/vlm-xxxx`: a reading id (reread --trial prints one) given as an element
        owners = [e for e in all_elements(ref.slug, retired=True) if e.ref.page == ref.page and (e.dir / "readings" / f"{ref.element}.json").exists()]
        if owners:
            raise FolioError(f"{ref.element} is a reading of {owners[0].ref}, not an element: dig-a retire {owners[0].ref} --reading {ref.element} --reason …")
    if ref.row or ref.version is not None:
        raise FolioError(f"retire takes a whole element (slug/pN/name), not '{a.ref}'. A reading is never retired: "
                         "adopt another one; doubts it raised close then, or settle them with dig-a confirm/decide")
    el = Element(ref).must_exist()
    if a.undo:
        if getattr(a, "dry_run", False):        # Mulhall c124: it unretired the part (pdf 728/744/746)
            say(f"{el.ref}: " + ("would be back in use" if el.state().get("retired") else "is not retired; nothing to undo") + ". Nothing done.")
            return
        el._append("unretire", lib.who(a.by), reason=a.reason)
        say(f"{el.ref} back in use: {a.reason}")
        return
    alone, lose = [], ""
    try:
        from . import witness as _W
        alone = _W.held_only_by(el)
        lose = _W.lose_said(el)
    except Exception:          # noqa: BLE001
        pass
    if getattr(a, "dry_run", False):          # R78: what would go with the part, before it goes
        say(f"{el.ref}: retiring it would take out of the page's record: {lose or 'nothing that can be counted'}. Nothing done.")
        if alone:
            say(f"  figures no other part of the page holds: {', '.join(f'{r} {f}' for r, f in alone[:10])}{' …' if len(alone) > 10 else ''}")
        return
    el._append("retire", lib.who(a.by), reason=a.reason)
    if lose:
        say(f"  out of the page's record with it: {lose}")
    say(f"{el.ref} retired: {a.reason}   (undo: dig-a retire {el.ref} --undo --reason ...)")
    if alone:
        rows_ = sorted({r for r, _ in alone})
        say(f"  for you to look at: {len(alone)} figure{'s' if len(alone) > 1 else ''} of {el.ref.element} are now held by no part of the page in use "
            f"({', '.join(f'{r} {f}' for r, f in alone[:10])}{' …' if len(alone) > 10 else ''}; rows {', '.join(rows_[:12])}). If they are printed, "
            f"something must hold them (a table the page prints that nobody extracted? a paragraph the reading dropped?): extract it, or undo.")


def cmd_unsure(a):
    """R113: the figure cells of a table (or one cell, or a row) where a reader could not make out a character: PaddleOCR-VL's own
    probability of each character it read on a crop of the cell, and the page OCR's confidence in the cell's word. It says where to look
    (reread on a smaller crop, then look), never what to write; nothing is written to the book."""
    from . import charconf
    ref = Ref.parse(a.ref).need("page", "element")
    el = Element(ref).must_exist()
    st = el.state()
    which = None
    if ref.row:
        cols = [ref.col] if ref.col else [c["id"] for c in st["columns"]]
        which = [(ref.row, c) for c in cols]
    model = not a.words_only
    if model and charconf.missing():
        say(f"({charconf.READER} cannot run here: {charconf.missing()}; the page OCR's confidence only)")
        model = False
    got = charconf.cells(el, which, model=model, at_least=a.at_least, below=a.below, say_=say)
    if a.json:
        print(json.dumps([{k: v for k, v in x.items() if k != "box"} for x in got], ensure_ascii=False, indent=1))
        return
    bad = sorted((x for x in got if x["unsure"]), key=lambda x: -max([p["doubt"] for p in x["places"]] or [0]))
    for x in bad:
        say(f"UNSURE {x['ref']}  stored {x['stored']!r}", *(f"      {t}" for t in x["says"]))
    src = f"{charconf.READER} and the page OCR" if model else "the page OCR"
    say(f"{len(bad)} of {len(got)} cells with a box: {src} could not make out a character"
        + (" (where to look: reread these on a smaller crop, then look; never write what a reader proposes)" if bad else ""))


def cmd_repeat(a):
    """R94: the repeat marks of a table and how each is read; or say, having looked at the print, that a mark is not a repeat mark
    (--not) or stands for another value (--stands-for), for one cell, a column (--col) or the whole table; --reset takes it back."""
    from . import repeats
    ref = Ref.parse(a.ref).need("page", "element")
    el = Element(ref).must_exist()
    st = el.state()
    col = ref.col or a.col
    if col and col not in [c["id"] for c in st["columns"]]:
        raise FolioError(f"{el.ref} has no column {col}")
    if a.no or a.stands_for is not None or a.reset:
        if sum(map(bool, (a.no, a.stands_for is not None, a.reset))) != 1:
            raise FolioError("one of --not, --stands-for VALUE, --reset")
        if a.stands_for is not None and not (ref.row and ref.col):
            raise FolioError("--stands-for names one cell (REF/ROW/COL): a column or a table has no single value")
        if not a.reset and not a.seen:
            raise FolioError("--seen: what is literally printed there, and what shows that it is not a repeat mark (or what it stands for)")
        says = None if a.reset else "not" if a.no else "value"
        el._append("repeat", lib.who(a.by), row=ref.row, col=col, says=says, value=a.stands_for, seen=a.seen)
        where = f"{el.ref}/{ref.row}/{col}" if ref.row else f"column {col} of {el.ref}" if col else f"{el.ref}"
        say(f"{where}: " + ("back to dig-a's reading of repeat marks" if a.reset else "not a repeat mark: it means what it prints" if a.no
                            else f"stands for '{a.stands_for}'") + (f"   (seen: {a.seen})" if a.seen else ""))
        return
    st = el.state()
    rep, order = repeats.of(el, st), list(st["rows"])
    marks = repeats.marks_of(el.ref.slug)
    for (r, c), x in st.get("repeat_says", {}).items():
        if x["says"] == "not":
            say(f"said by {x.get('by')}: " + (f"{r}/{c}" if r else f"column {c}" if c else "the whole table") + f": not a repeat mark   (seen: {x.get('seen')})")
    if not rep:
        say(f"{el.ref}: no cell is read as a repeat mark (marks of this book: {', '.join(marks) or 'none'})")
        return
    for (r, c), x in sorted(rep.items(), key=lambda kv: (order.index(kv[0][0]), kv[0][1])):
        if col and c != col or ref.row and r != ref.row:
            continue
        printed = st["rows"][r][c]
        how = (f"said by {x['said']}: stands for '{x['value']}'" if x.get("said") else
               f"'{x['value']}'" + (f" (read against {x['from']})" if x.get("part") else f" (as {x['from']})") if x["from"] else
               "NOT SETTLED: " + " or ".join(repr(e) for e in x["either"]) if x.get("either") else "nothing it can be read against here: left as printed")
        say(f"  {r}/{c}  '{printed}'  ->  {how}")
    n = sum(1 for x in rep.values() if x["value"] is None)
    say(f"{len(rep)} cells with a repeat mark, {n} not settled. A mark that is not one (inches, a sign of this table): dig-a repeat {el.ref}/ROW/COL --not --seen \"…\" "
        f"(or --col COL, or the whole table); one that stands for another value: --stands-for VALUE --seen \"…\"")


def cmd_key(a):
    """Correct a footnote key the reader set aside beside a figure: set another key, or remove one it imagined."""
    ref = Ref.parse(a.ref).need("page", "element", "row", "col")
    el = Element(ref).must_exist()
    before = el.keys().get((ref.row, ref.col))
    el._append("key", lib.who(a.by), row=ref.row, col=ref.col, key=None if a.remove else a.set, before=before, seen=a.seen)
    say(f"{ref}: key {before!r} -> {None if a.remove else a.set!r}   (seen: {a.seen})")


def cmd_note(a):
    ref = Ref.parse(a.ref).need("page", "element") if a.withdraw else Ref.parse(a.ref).need("page", "element", "row")      # a withdrawal names the note, not the cell
    el = Element(ref).must_exist()
    st = el.state()
    if ref.row and ref.row not in st["rows"]:
        raise FolioError(f"{el.ref} has no row {ref.row}")
    if ref.col and ref.col not in [c["id"] for c in st["columns"]]:      # a note on no cell is lost (French ratio unit)
        raise FolioError(f"{el.ref} has no column {ref.col}: its columns are {', '.join(c['id'] for c in st['columns'])}")
    if a.withdraw:
        n = int(a.withdraw.lstrip("n"))
        ev = next((e for e in el.events() if e["n"] == n and e["event"] == "note"), None)
        if not ev:
            raise FolioError(f"{el.ref} has no note n{n}")
        el._append("note", lib.who(a.by), row=ev.get("row"), col=ev.get("col"), text=f"withdraws note n{n}: {a.text}", withdraws=n)
        say(f"note n{n} on {el.ref} withdrawn (kept in the log)")
        return
    ev = el.note(ref.row, ref.col, a.text, lib.who(a.by), cites=_cites_of(el, a, st))
    say(f"noted on {ref} as n{ev['n']}   (withdraw: dig-a note {el.ref} --withdraw n{ev['n']} --text …)"
        + (f"   cites: {_cites_say(ev['cites'])}" if ev.get("cites") else ""))


def _issue_where(a) -> tuple[str | None, set | None, str | None]:
    """`dig-a issues` names where: (source, pages, element) from SOURCE[/pN[/PART]], a second WHERE (pN, pN-M, pN/PART) and --page."""
    if not a.source:
        return None, None, None
    only = Ref.parse(a.source)
    pages = {only.page} if only.page is not None else None
    part = only.element
    w = (getattr(a, "where", None) or "").strip().strip("/")
    if w:
        m = re.fullmatch(r"p(\d+)(?:-p?(\d+))?(?:/([^/]+))?", w)
        if not m:
            raise FolioError(f"'{w}': name a page (p95), pages (p95-102) or a part of a page (p95/exp)")
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        pages, part = set(range(lo, hi + 1)), m.group(3) or part
    if getattr(a, "page", None):
        pages = (pages or set()) | set(a.page)
    return only.slug, pages, part


def issue_matches(i: dict, st: dict, a) -> bool:
    """The filters of `dig-a issues`: --decided (open, with a working decision), --why CODE[,CODE] (any of them), --use-printed (the value
    to use is what the cell prints: a doubt left open on a figure the agent read as printed)."""
    if getattr(a, "decided", False) and not (i["open"] and i.get("decision")):
        return False
    if getattr(a, "why", None) and not set(c.strip() for c in a.why.split(",")) & set(i.get("why") or []):
        return False
    if getattr(a, "use_printed", False):
        from .refresh import _flat
        v = (st["rows"].get(i.get("row")) or {}).get(i.get("col")) if i.get("row") and i.get("col") else None
        if i.get("use") is None or v is None or _flat(i["use"]) != _flat(v):
            return False
    return True


def cmd_issues(a):
    slug0, pages, part = _issue_where(a)      # a source, or a page or element of one; WHERE and --page narrow it (c164, c213)
    slugs = [slug0] if slug0 else [d.parent.name for d in sorted((lib.home() / "sources").glob("*/source.json"))]
    n = 0
    for slug in slugs:
        for el in all_elements(slug, pages=pages):
            if (pages is not None and el.ref.page not in pages) or (part and el.ref.element != part):
                continue
            est = el.state()
            for i in est["issues"].values():
                if (i["open"] or a.all) and issue_matches(i, est, a):
                    ref = Ref(slug, el.ref.page, el.ref.element, None, i.get("row"), i.get("col"))
                    blank = bool(i.get("row") and i.get("col") and i["open"] and not (est["rows"].get(i["row"], {}).get(i["col"]) or "").strip())
                    codes = " ".join(f"{ax}:{','.join(i[ax])}" for ax in ("why", "evidence") if i.get(ax))
                    say(f"{i['id']}  {ref}  {'open' if i['open'] else i.get('outcome')}  [{i['found_by']}]{f' [{codes}]' if codes else ''}"
                        f"{' [BLANK CELL: wrong row?]' if blank else ''}  "
                        + (f"'{i['value']}': " if i.get("value") is not None else "") + i["reason"]
                        + (f"   DECIDED MEANWHILE: {i['decision']}" + (f" [use: {i['use']}]" if i.get("use") else "") if i.get("decision") else ""))
                    n += 1
    say(f"{n} " + ("issues" if a.all else "open issues"))


def _say_unit_comments(slug: str, unit: dict, done: bool = False) -> None:
    """Open reviewer comments on a unit's pages (R19): read, act on and answer each before the unit is settled."""
    from . import harness as H
    cs = H.unit_comments(slug, unit)
    if not cs:
        return
    say(f"{'still ' if done else ''}{len(cs)} open reviewer comment{'s' if len(cs) > 1 else ''} on this unit's pages"
        + (": answer them (dig-a comments " + slug + " --answer cNNN --text … --cause cNNN | --no-error …)" if done else
           " (read each, act on it, answer it before the unit is done):"))
    for c in cs[:20]:
        say(f"  {c['id']} p{c.get('page')} {c.get('ref') or ''}: {str(c.get('text') or '')[:140]}")


def cmd_harness(a):
    from . import harness as H
    if a.action == "refresh-list" and a.source == "all":      # R51: every book's stale units, one line each
        return _refresh_list_all(a)
    s = lib.source(a.source)
    slug, by = s["slug"], getattr(a, "by", None)

    run_id = os.environ.get("DIGA_RUN")          # R57: what a harness run does is recorded with its run id

    def log(kind, **f):
        return lib.append_jsonl(H.log_path(slug), lambda ex: {"event": kind, "at": lib.now(), "by": lib.who(by), **f, **({"run": run_id} if run_id else {})})
    if a.action in ("run", "runs"):
        return _harness_run(a, slug)
    if a.action == "init":
        if H.path(slug).exists():
            raise FolioError(f"{H.path(slug)} exists; edit it")
        H.path(slug).write_text(H.TEMPLATE.format(slug=slug))
        say(f"wrote {H.path(slug)}: its only unit is `plan`, the survey that fills it in (docs/harness.md)",
            f"next (coordinator): `dig-a harness run {slug} --note FILE` launches the plan agent on Opus (skill new-book). "
            "The coordinator does not do the survey itself.")
        return
    h, st, since = H.state(slug)
    if a.action == "status":
        counts = {}
        for u in st.values():
            counts[u["state"]] = counts.get(u["state"], 0) + 1
        say(f"{slug}: {len(st)} units: " + ", ".join(f"{n} {k}" for k, n in counts.items()) + f"; {since} done since the last improvement step")
        from . import cost as C
        cl = C.book_line(slug)
        if cl:
            say(cl)
        for uid, u in st.items():
            if u["state"] != "todo" or a.all:
                say(f"  {uid:8} {u['state']:8} {u['unit'].get('title', '')[:50]:50} " + (f"pdf {u['unit']['pages'][0]}-{u['unit']['pages'][-1]}" if u['unit'].get('pages') else "whole book")
                    + (f"  {u.get('by', '')}" if u.get("by") else "") + (f"  (rejected: {u['why'][:60]})" if u.get("why") else ""))
        try:                    # R1/R2/R5/R44: what done units lack today; one source with `dig-a progress` (progress.coverage_now)
            from . import progress as P
            cv = P.coverage_now(slug)
            if cv["tables"]:
                say(f"printed structure: {cv['recorded']} of {cv['tables']} tables of done units have a recorded header, "
                    f"{cv['said_none']} said to have no head (dig-a structure {slug} --backfill lists the rest)")
            _out = H.read_outside_units(slug)
            if _out:
                say(f"READ PAGES IN NO UNIT: {len(_out)} (pdf {H._spans(_out)}): nothing refreshes them and no loop sees them. Give each a unit in "
                    "harness.toml (a book step), or retire a scratch reading / record the page as left out with why")
            say(f"pages not pinned: {cv['pages_never_pinned']}; pins out of date: {cv['pages_pin_outdated']} pages; pages with no layout or word boxes: "
                f"{cv['pages_no_layout']}; tables of done units without printed structure: {cv['no_structure']} of {cv['tables']}"
                + (f" (dig-a repin {slug} lists the pages, --run does them)" if cv["repin_pages"] else ""))
        except Exception:          # noqa: BLE001  (a status line never fails the status)
            pass
        try:                    # R51: accepted units against today's system
            from . import refresh as R
            n = R.summary(R.book(slug))
            say(f"refresh: {n['up_to_date']} of {n['units']} accepted units up to date with today's system, {n['stale']} stale ({n['items']} items; "
                f"dig-a harness refresh-list {slug}); {n['refreshed']} refreshed")
        except Exception:          # noqa: BLE001  (a status line never fails the status)
            pass
        try:                    # R110: doubts that wait on places not read yet (read those first?), and those that come back
            from . import waits as W
            wl = W.status_line(slug)
            if wl:
                say(wl)
        except Exception:          # noqa: BLE001  (a status line never fails the status)
            pass
        try:                    # R42: one line of trend, the last wave against the one before
            from . import progress as P
            tl = P.trend_line(slug)
            if tl:
                say(tl)
        except Exception as e:     # noqa: BLE001  (a status line never fails the status)
            say(f"progress: not computed ({type(e).__name__}: {e})")
        cc = H.comment_counts(slug)
        if cc["comments"]:      # R34: what reviewers found that no check caught
            say(f"reviewer comments: {cc['comments']}; caught by a reviewer (a real error, filed as {len(cc['complaints'])} complaints): {cc['caught']}; "
                f"no error: {cc['no_error']}; open: {cc['open']}; answered with no cause recorded: {cc['uncaused']}")
        try:                    # R63: comments whose cause holds across the book wait for its improvement step
            for l in H.book_reach_lines(slug):
                say(l)
        except Exception:          # noqa: BLE001  (a status line never fails the status)
            pass
        g = H.gate(slug)
        if g:
            say("GATE: " + g)
        fb = H.feedback(slug)
        if fb:
            say(f"what agents said about the harness since the last improvement step ({len(fb)}):")
            for l in fb:
                say("  " + l)
        return
    if a.action == "next":
        g = H.project_gate() or H.gate(slug)
        if g:
            raise FolioError(g)
        mine = [u for u in st.values() if u["state"] == "claimed" and u.get("by") == lib.who(a.by)]
        if mine:        # one unit at a time: a second claim leaves the first held by nobody working on it (FAO wave 8)
            raise FolioError(f"you hold {mine[0]['unit']['id']} already: finish it (dig-a harness done) or give it back "
                             f"(dig-a harness release {slug} {mine[0]['unit']['id']}) before taking another")
        todo = [u for u in st.values() if u["state"] == "todo"]
        if not todo:
            say("no unit left to hand out")
            return
        u = todo[0]["unit"]
        held = [x for x in st.values() if x["state"] == "claimed"]
        if held:       # a unit held by a name that is not this one: maybe this agent under another --by (French c007), maybe someone else
            print("NOTE: " + "; ".join(f"{x['unit']['id']} is claimed by '{x.get('by')}' since {str(x.get('at', ''))[:16]}" for x in held)
                  + f". You are '{lib.who(a.by)}'. If one of those is yours under another name, give it back (dig-a harness release {slug} UNIT --by NAME) "
                  "or finish it; names must stay the same for one agent.", file=sys.stderr)
        log("claimed", unit=u["id"], fingerprint=H.fingerprint(slug, h))     # what the harness was when this unit was handed out
        say(H.brief(slug, u, h))
        _say_unit_comments(slug, u)
        try:                    # R44: comments elsewhere whose cause reaches every book; R63: this book's book-reach comments
            for l in H.reach_pointers(slug) + H.book_reach_lines(slug):
                say(l)
        except Exception:      # noqa: BLE001  (a pointer never stops a unit being handed out)
            pass
        return
    if a.action in ("refresh-list", "refresh") or getattr(a, "refresh", False):
        return _refresh(a, slug, h, st, log)
    if a.action == "brief":
        say(H.brief(slug, st[a.unit]["unit"], h))
        return
    if a.action == "release":
        log("released", unit=a.unit)
        say(f"{a.unit} back to todo")
        return
    if a.action == "done" and a.unit == "comments":      # R63: a comments run: every comment it was given answered, its pages' checks
        from . import runner
        if not a.report or not Path(a.report).is_file():
            raise FolioError("--report FILE is required")
        run, _ = runner.active_run()
        if not run or run.get("kind") != "comments" or run.get("slug") != slug:
            raise FolioError(f"the comments of {slug} are finished only inside their run (dig-a harness run {slug} --comments)")
        report = Path(a.report).read_text().strip()
        problems = runner.comments_problems(slug, run, h, report)
        if problems:
            log("comments_rejected", unit="comments", comments=run.get("comments"), why="; ".join(problems)[:2000])
            raise FolioError("the comments run is not accepted:\n  " + "\n  ".join(problems))
        log("comments_passed", unit="comments", comments=run.get("comments"), pages=run.get("pages"), report=report)
        say(f"comments {', '.join(run.get('comments') or [])} answered; the pages' checks pass (no unit is marked done)")
        return
    if a.action == "done" and str(a.unit or "").startswith("trial-"):       # a trial: the same checks on its pages, no unit marked done
        from . import runner
        if not a.report or not Path(a.report).is_file():
            raise FolioError("--report FILE is required")
        run, _ = runner.active_run()
        pages = (run or {}).get("pages") if (run or {}).get("unit") == a.unit else None
        if not pages:
            raise FolioError(f"{a.unit}: a trial is finished only inside its run (dig-a harness run {slug} --trial --pages …)")
        report = Path(a.report).read_text().strip()
        problems = H.verify(slug, runner.trial_unit(run), h, fresh=True, report=report)
        if problems:
            log("trial_rejected", unit=a.unit, why="; ".join(problems)[:2000])
            raise FolioError(f"{a.unit} not passed:\n  " + "\n  ".join(problems))
        log("trial_passed", unit=a.unit, report=report, pages=pages)
        say(f"{a.unit} passed (a trial: no unit is marked done)")
        return
    if a.action == "done" and getattr(a, "dry_run", False):
        # what hand-in would refuse now, recorded nowhere (Censo c003: done was the only way to see it, and it accepted the plan at
        # once with a placeholder report). Without --report, the report's own checks are run on an empty one and said apart.
        if a.unit not in st:
            raise FolioError(f"no unit '{a.unit}' in {slug}'s harness")
        report = Path(a.report).read_text().strip() if a.report and Path(a.report).is_file() else ""
        problems = H.verify(slug, st[a.unit]["unit"], h, fresh=True, report=report)
        say(f"{a.unit}: " + ("hand-in would accept it now" if not problems else f"hand-in would refuse it ({len(problems)}):\n  " + "\n  ".join(problems))
            + ("" if report else "\n(no --report given: what is said about the report is about an empty one)") + "\nnothing recorded (--dry-run)")
        return 1 if problems else 0
    if a.action == "done":
        if not a.report or not Path(a.report).is_file():
            raise FolioError("--report FILE is required: what was done, errors found, what was not verified, what was improved")
        report = Path(a.report).read_text().strip()
        problems = H.verify(slug, st[a.unit]["unit"], h, fresh=True, report=report)
        _say_ocr_cells(slug, st[a.unit]["unit"])
        if problems:
            log("rejected", unit=a.unit, why="; ".join(problems)[:2000])
            raise FolioError(f"{a.unit} not accepted:\n  " + "\n  ".join(problems))
        log("done", unit=a.unit, report=report, structure=True, placement=True, faithful=True, refs=True)     # R61: accepted under the structure check (a recheck holds it to it)
        say(f"{a.unit} accepted")
        try:        # the recheck at the next step need not run it again while nothing on its pages changes
            H.remember_pass(slug, a.unit, H.unit_signature(slug, st[a.unit]["unit"], H.book_signature(slug), H.left_out_pages(slug)))
        except OSError:
            pass
        _say_unit_comments(slug, st[a.unit]["unit"], done=True)
        from . import cost as C
        cl = C.unit_line(slug, a.unit)
        if cl:
            say(cl)
        if st[a.unit]["unit"].get("kind") != "plan":
            plines, pbad = H.pin_summary(slug, st[a.unit]["unit"])
            for l in plines:
                say(l)
            if pbad and not (h.get("done") or {}).get("pin"):
                say(f"pin: {len(pbad)} tables not pinned or stale (not required here: set `pin = true` under [done] in harness.toml to require it)")
        g = H.gate(slug)
        if g:
            say("GATE: " + g)
        return
    def recheck():
        r = H.recheck(slug, h, st, say, full=getattr(a, "full", False))
        say(f"recheck: {r['run']} units run, {r['skipped']} unchanged since they passed (not run again; --full runs them), "
            f"{r['failing']} no longer pass; {r['sec']:.0f} s")
        return r
    if a.action == "recheck":
        r = recheck()
        say(f"{r['units']} accepted units rechecked under today's checks; {r['failing']} no longer pass")
        return
    if a.action == "improve":
        if getattr(a, "dry_run", False):
            raise FolioError("--dry-run is not supported for improve (it always records the step for real): drop --dry-run, or use "
                              "`dig-a harness status` to see what a step would need first")
        if not (a.what and a.result):
            raise FolioError("--what and --result are required: what was tried or changed, and what it measured")
        _require_judged(a, f"dig-a judge library/sources/{slug} --book {slug} --why \"…\"")
        with H.improve_lock(slug):
            return _improve(a, slug, h, st, log, recheck)
    raise FolioError(f"unknown action {a.action}")


def _harness_run(a, slug):
    """R57: dig-a launches the agent (runner.py): `harness run SLUG [UNIT] [--wave|--step|--refresh] [--note FILE] [--dry-run]`, `harness runs SLUG`."""
    from . import runner
    if a.action == "runs":
        rs = runner.list_runs(slug, a.limit or 20)
        for r in rs:
            u = r.get("usage") or {}
            lk = runner.looks_of(r) if r.get("status") == "ended" else None      # R108: pictures the agent opened, crossreads it ran
            say(f"{r['id']:44} {r['kind']:7} {str(r.get('unit') or ''):12} {r['model']:7} {r.get('status'):8} exit {r.get('exit', '-')!s:3} "
                f"{r.get('seconds', '-')!s:>5} s  ${r.get('cost_usd') if r.get('cost_usd') is not None else '-'}  out {u.get('output', '-')}  "
                + (f"pics {lk['pictures']} xr {lk['crossreads']}  " if lk else "")
                + f"{str(r.get('why') or '')[:90]}")
        if not rs:
            say(f"no runs of {slug} yet")
        return
    try:
        if getattr(a, "comments", False):
            return runner.run_comments(slug, note=a.note, dry_run=a.dry_run, say=say)
        if getattr(a, "trial", False):
            if not getattr(a, "pages", None):
                raise FolioError("--trial needs --pages, e.g. --pages 1106-1107 (one to four pdf pages)")
            return runner.run_trial(slug, a.pages, note=a.note, dry_run=a.dry_run, say=say)
        if getattr(a, "until_settled", False):          # R89: units, then triage and runs until nothing is left an agent could settle
            from . import settling
            return settling.run(slug, units=a.units or 0, rounds=a.rounds, note=a.note, dry_run=a.dry_run, say=say, catch_up=not a.no_catch_up)
        if a.wave:
            return runner.run_wave(slug, a.n, note=a.note, dry_run=a.dry_run, say=say)
        return runner.run_one(slug, a.unit, step=a.step, refresh=a.refresh, note=a.note, dry_run=a.dry_run, take_over=a.take_over, say=say)
    except runner.Busy as e:
        print(f"dig-a: {e}", file=sys.stderr)
        return 5


def _say_ocr_cells(slug: str, unit: dict) -> None:
    """Hand-in (`harness done`, also with --refresh): the figures on the unit's pages the page's OCR reads otherwise that nobody checked
    against the print (refresh.ocr_cells). Each waits for a person in the viewer and stays on the unit's refresh list (kind ocr) until it
    is checked or fixed; not a reason to refuse."""
    from . import refresh as R
    lines = R.ocr_lines(slug, unit)
    if lines:
        say("figures the OCR reads otherwise, never checked against the print (each waits for a person in the viewer and stays on "
            "`harness refresh-list` until checked: dig-a confirm REF/ROW/COL --no-doubt --seen \"…\" --outcome \"as printed\", or fixed):")
        for l in lines:
            say(l)
    left = R.left_lines(slug, unit)
    if left:        # never a reason to refuse: the agent looks again at each and settles it, or says why it stays
        say("doubts left for a person that your own decision settles (each stays on `harness refresh-list`, kind left, until settled or "
            "decided again): a misprint or rounding read as printed is settled as printed; a value to use you say closes a sum is "
            "restored with the claim (--settled-by sum:…), which dig-a checks. Look at each on the print again first:")
        for l in left:
            say(l)
    try:
        wl = R.waits_lines(slug, unit)
    except Exception:          # noqa: BLE001  (a listing never stops a hand-in)
        wl = []
    if wl:          # R110: never a reason to refuse; each stays on `harness refresh-list`, kind waits
        say("doubts that print elsewhere in the book would settle (R110): a place read now settles them or is cited; one that says "
            f"another place would settle it finds that place (the map first: dig-a map {slug} --for REF/ROW/COL) and reads it, or "
            "records it (--waits-on pN[/PART][:what]) so the doubt comes back when it is read:")
        for l in wl:
            say(l)


def _refresh_item_lines(c: dict, full: bool = True, every: bool = False) -> list[str]:
    """An accepted unit's refresh items, one line each (with the fix when `full`). An item's line names only its first few cells
    ('… and K more'); `every` (refresh-list UNIT --all) prints every one under it (c231, c233)."""
    from . import refresh as R
    out = []
    for s_ in c.get("stays") or []:
        out.append(f"  answered ({s_['by']}): [{s_['kind']}] {s_['where']} {s_['key']}: stays because: {s_['because']}")
    for i, it in enumerate(c["items"], 1):
        out.append(f"  {i:2}. [{it['kind']}] {it['where']}: {it['what']}" + ("  (mechanical)" if it.get("mechanical") else ""))
        if every or it.get("show_every"):
            out += [f"        - {x}" for x in R.every_line(it)]
        if full:
            out.append(f"      fix: {it['fix']}")
            for L in (it.get("lessons") or [])[:3]:
                out.append(f"      lesson {L['id']}: \"{L['words'][:160]}\"")
            if it.get("tool_fixes"):
                out.append(f"      tool fixes since acceptance that redoing this takes: {len(it['tool_fixes'])} ({', '.join(it['tool_fixes'])})")
    return out


def _refresh_unit_line(c: dict) -> str:
    kinds = " ".join(f"{k}:{v}" for k, v in sorted(c["counts"].items(), key=lambda kv: -kv[1]))
    return (f"  {c['unit']:14} accepted {str(c['accepted'] or 'before the log')[:16]:16} step {c['step_since']:>2}/{c['step_now']}"
            + (f" refreshed {str(c['refreshed'])[:16]}" if c["refreshed"] else "")
            + f"  {len(c['items']):3} items  {kinds}" + (f"  lessons: {', '.join(x.split('/')[-1] if x.startswith(c['slug']) else x for x in c['lessons_applied'])}"
                                                         if c["lessons_applied"] else "")
            + (f"  [refresh claimed by {c['claimed']}]" if c.get("claimed") else "")
            + (f"  behind: {'; '.join(_behind_say(b) for b in c['behind'][-3:])}" if c.get("behind") else ""))


def _behind_say(b: dict) -> str:
    return (f"{b['what']} ({', '.join(b['items'])}" if b["source"] == "checklist" else f"{b['source']} step {b['at'][:10]} ({', '.join(b['items'])}") + (f": open {', '.join(b['open'])}" if b["open"] else ": nothing open") + ")"


def _refresh_list_all(a):
    from . import harness as H, refresh as R
    tot = {"units": 0, "stale": 0, "items": 0}
    for slug in H.books():
        try:
            cls = R.book(slug)
        except FolioError:
            continue
        n = R.summary(cls)
        for k in tot:
            tot[k] += n[k]
        say(f"{slug}: {n['units']} accepted units, {n['up_to_date']} up to date, {n['stale']} stale, {n['items']} items "
            f"({', '.join(f'{k} {v}' for k, v in sorted(n['by_kind'].items(), key=lambda kv: -kv[1]))}); {n['mechanical']} mechanical; "
            f"{n['with_lessons']} units with a comment's lesson; {n['refreshed']} refreshed")
    say(f"all books: {tot['units']} accepted units, {tot['stale']} stale, {tot['items']} items; system now: {R.system()['label']}")


def _refresh(a, slug, h, st, log):
    """R51: `harness refresh-list` (what today's system expects of accepted units and they lack), `harness refresh` (claim one and print
    its refresh brief), `brief --refresh`, `release --refresh`, `done --refresh` (record it as up to date with today's system)."""
    from . import harness as H, refresh as R
    if a.action == "refresh-list":
        cls = R.book(slug, a.unit)
        if a.unit and not cls:
            raise FolioError(f"{a.unit} is not a unit of {slug}")
        if getattr(a, "json", False):
            print(json.dumps({"system": R.system(), "summary": R.summary(cls), "units": cls}, ensure_ascii=False, indent=1))
            return
        if a.unit:
            c = cls[0]
            say(_refresh_unit_line(c).strip())
            say(f"system now: {R.system()['label']}; this unit: accepted at step {c['step_accepted']}, up to date with step {c['step_since']}"
                + (f" (refreshed {c['refreshes']}x, last {str(c['refreshed'])[:16]})" if c["refreshes"] else ""))
            for b in c.get("behind") or []:
                say(f"  system change not caught up with: {_behind_say(b)} — {b['what'][:140]}")
            for l in _refresh_item_lines(c, every=a.all):
                say(l)
            if c["lessons_not_applying"]:
                say(f"  lessons since acceptance that do not apply here (no gap of their kind): {len(c['lessons_not_applying'])}")
            if not c["items"]:
                say("  up to date: nothing to refresh")
            return
        n = R.summary(cls)
        say(f"{slug}: {n['units']} accepted units under {R.system()['label']}: {n['up_to_date']} up to date, {n['stale']} stale, {n['items']} items "
            f"({', '.join(f'{k} {v}' for k, v in sorted(n['by_kind'].items(), key=lambda kv: -kv[1]))}); {n['mechanical']} mechanical (pins: "
            f"dig-a repin {slug} --run); {n['refreshed']} refreshed so far. Oldest first, then most items:")
        for c in cls[:a.limit or len(cls)]:
            if c["items"] or a.all:
                say(_refresh_unit_line(c))
        try:                    # R110: which places, read first, would bring waiting doubts back
            from . import waits as W
            wl = W.status_line(slug)
            if wl:
                say(wl)
        except Exception:          # noqa: BLE001
            pass
        say(f"one unit's list: dig-a harness refresh-list {slug} UNIT; start a refresh: dig-a harness refresh {slug} UNIT --by NAME")
        return
    if not a.unit or a.unit not in st:
        raise FolioError(f"name a unit of {slug}: dig-a harness refresh-list {slug} lists them")
    u = st[a.unit]
    if u["state"] != "done" or u["unit"].get("kind") == "plan":
        raise FolioError(f"{a.unit} is {u['state']}: only an accepted unit is refreshed (a unit not yet done is taken with `harness next`)")
    times = R.unit_times(slug)
    claim = (times.get(a.unit) or {}).get("claimed")
    if a.action == "refresh":
        if claim and claim.get("by") != lib.who(a.by):          # a claim held by a harness run that has ended (it was cut off) is free
            from . import runner as _rn
            m = re.search(r"\brun (\S+?)\)?$", str(claim.get("by") or ""))
            old = _rn.find_run(m.group(1)) if m else None
            if old and old.get("status") == "ended":
                log("refresh_released", unit=a.unit, why=f"its run {old['id']} ended ({old.get('why') or 'no outcome'}) without finishing")
                claim = None
        if claim and claim.get("by") != lib.who(a.by):
            raise FolioError(f"{a.unit} is being refreshed by '{claim.get('by')}' since {str(claim.get('at'))[:16]} "
                             f"(dig-a harness release {slug} {a.unit} --refresh --by THEM gives it back)")
        mine = [x for x in st.values() if x["state"] == "claimed" and x.get("by") == lib.who(a.by)]
        mine += [{"unit": {"id": k}} for k, v in times.items() if v.get("claimed") and v["claimed"].get("by") == lib.who(a.by) and k != a.unit]
        if mine:
            raise FolioError(f"you hold {mine[0]['unit']['id']} already: finish it or give it back before taking another")
        c = R.checklist(slug, u["unit"], times)
        if not claim:
            log("refresh_claimed", unit=a.unit, system=R.system(), items=c["counts"], n_items=len(c["items"]),
                lessons=c["lessons_applied"], step_since=c["step_since"])
        say(R.brief(slug, c))
        return
    if a.action == "brief":
        say(R.brief(slug, R.checklist(slug, u["unit"], times)))
        return
    if a.action == "release":
        if not claim:
            raise FolioError(f"{a.unit} has no refresh under way")
        log("refresh_released", unit=a.unit)
        say(f"refresh of {a.unit} given back")
        return
    if a.action == "done":
        if not claim:
            raise FolioError(f"{a.unit} has no refresh under way: start one with dig-a harness refresh {slug} {a.unit} --by NAME")
        if not a.report or not Path(a.report).is_file():
            raise FolioError("--report FILE is required: per item what you did or why it stays, values changed, what you did not verify")
        report = Path(a.report).read_text().strip()
        ch = R.changes_since(slug, u["unit"], claim["at"])
        problems = R.refresh_problems(ch) + H.verify(slug, u["unit"], h, fresh=True)
        problems += [p for p in H.new_work_problems(slug, u["unit"], claim["at"]) if p not in problems]      # R78: what the refresh made is new work
        _say_ocr_cells(slug, u["unit"])          # shown whether the refresh is accepted or not; never a reason to refuse
        if problems:
            log("refresh_rejected", unit=a.unit, why="; ".join(problems)[:2000])
            raise FolioError(f"refresh of {a.unit} not accepted:\n  " + "\n  ".join(problems))
        after = R.checklist(slug, u["unit"], R.unit_times(slug))
        rec = log("refreshed", unit=a.unit, report=report, system=R.system(), items_before=claim.get("items"), n_before=claim.get("n_items"),
                  items_after=after["counts"], n_after=len(after["items"]), left=[f"[{x['kind']}] {x['where']}: {x['what'][:160]}" for x in after["items"]][:40],
                  corrections=len(ch["corrections"]), dropped=ch["dropped"], events=ch["events"])
        try:
            H.remember_pass(slug, a.unit, H.unit_signature(slug, u["unit"], H.book_signature(slug), H.left_out_pages(slug)))
        except OSError:
            pass
        mins = (R._ts(rec["at"]) - R._ts(claim["at"])) / 60 if R._ts(claim["at"]) else None
        say(f"{a.unit} refreshed: up to date with {R.system()['label']}; items {claim.get('n_items')} -> {len(after['items'])}, "
            f"{len(ch['corrections'])} values corrected, {ch['events']} events" + (f", {mins:.0f} min" if mins is not None else ""))
        rest = R.checklist(slug, u["unit"], R.unit_times(slug))      # lessons before now no longer apply; gaps that stay are listed
        if rest["items"]:
            say(f"still listed ({len(rest['items'])}): they stay in `harness refresh-list` until fixed")
            ls_ = _refresh_item_lines(rest, full=False)
            for l in ls_[:20]:
                say(l)
            if len(ls_) > 20:
                say(f"  … and {len(ls_) - 20} more lines: dig-a harness refresh-list {slug} {a.unit} --all prints every one")
        for cid in H.close_refreshed(slug, a.unit, a.by):      # 'fix ready, awaiting refresh' complaints whose pages are now refreshed
            say(f"complaint {cid} closed: the refresh has run on its pages")
        _say_unit_comments(slug, u["unit"], done=True)
        return
    raise FolioError(f"--refresh goes with refresh, brief, release or done")


def _improve(a, slug, h, st, log, recheck):
    """`harness improve`: the gates, then the step is recorded at once (`improved`), then the benchmark and the recheck, whose results
    follow as `improved_result`: a run cut off by a shell's time limit has still recorded the step (a French step printed 'recorded' and
    never was), and the next `improve` is refused as a duplicate, not run twice."""
    from . import harness as H
    if True:
        cg = H.complaint_gate(slug)
        if cg:
            raise FolioError("the complaints agents reported are not all handled:\n  " + "\n  ".join(cg))
        bn = H.brief_size_note(slug, h)
        if bn:
            say(bn)
        fb = H.feedback(slug)
        evs = H.events(slug)
        last = max([i for i, e in enumerate(evs) if e["event"] == "improved"], default=-1)
        done_units = {e["unit"] for e in evs[last + 1:] if e["event"] in ("done", "refreshed")}      # a unit worked again is work a step can rest on
        if last >= 0 and not done_units:     # Indisch recorded two or three steps minutes apart: they inflated the count toward the project step
            raise FolioError(f"a step was recorded at {evs[last]['at'][:16]} and no unit has been done since: not recording a second step. "
                             "Finish a unit (`dig-a harness done`) first; to add to the last step, say so in the next unit's report")
        before = next((e.get("fingerprint") for e in evs[last + 1:]                     # the harness as the wave's work began
                       if e["event"] == "claimed" and e["unit"] in done_units), None)
        now = H.fingerprint(slug, h)
        if fb and now == before and not a.harness_unchanged_because:
            raise FolioError(f"{len(fb)} reports said something about the harness since the last step, and neither harness.toml nor its brief "
                             f"changed. Change them, or say why not with --harness-unchanged-because \"…\":\n  " + "\n  ".join(fb))
        # R43: a measured reading trial each step (dig-a reading-trial), or a reason; the free-text --reading-trial is taken only from a
        # book with no benchmark to measure on
        since_at = evs[last]["at"] if last >= 0 else ""
        trials = [e for e in lib.read_jsonl(lib.source_dir(slug) / "benchmark.jsonl") if e.get("trial") and e.get("at", "") > since_at]
        has_bench = bool((h.get("benchmark") or {}).get("elements"))
        # a reading change serves the pages still to be read: a book whose units are all accepted has none, and its step asks for no trial
        if not a.no_reading_trial_because and not trials and not any(u["state"] != "done" for u in st.values() if u["unit"].get("kind") != "plan"):
            a.no_reading_trial_because = "every unit of the book is accepted: no page is left that a reading change would be used on"
        if not (trials or a.no_reading_trial_because or (a.reading_trial and not has_bench)):
            raise FolioError(
                ("no reading trial was run since the last step: run one (`dig-a reading-trial " + slug + " --change \"…\" --hint FILE | --prompt-note … | "
                 "--box pad:N | --model …`; `--ideas` lists some), or say why none (--no-reading-trial-because \"…\", e.g. every table of the book "
                 "is typed from crops)") if has_bench else
                ("say what reading change was tried on a fresh page this step (--reading-trial \"hint X on p N: a/b cells wrong before, c/d after\"), "
                 "or why none was (--no-reading-trial-because \"…\"); better: list 3-4 settled tables under [benchmark] so `dig-a reading-trial` can measure it"))
        from . import refresh as R
        # part C: a book step that changed its brief or checks (harness.toml) says how its accepted units catch up; an unchanged one need not
        changed = bool(before) and now != before
        cu = (R.catch_up(getattr(a, "refresh_item", None), getattr(a, "no_refresh_because", None), project=False)
              if changed or getattr(a, "refresh_item", None) else {"refresh_items": [], "checklist": R.CHECKLIST, "no_refresh_because": None})
        tr = trials[-1] if trials else None
        trial_rec = {k: tr.get(k) for k in ("at", "change", "options", "baseline", "trial_wrong", "figures", "noise", "verdict", "kept")} if tr else None
        rec = log("improved", what=a.what, result=a.result, fingerprint=now, feedback=fb, unchanged_because=a.harness_unchanged_because,
                  reading_trial=a.reading_trial or (f"{tr['change']}: {tr['verdict']} ({tr['trial_wrong']} against {tr['baseline']} of {tr['figures']}, "
                                                    f"noise ±{tr['noise']})" if tr else None),
                  reading_trial_record=trial_rec, no_reading_trial_because=a.no_reading_trial_because, recheck={"pending": True},
                  expects=getattr(a, "expects", None), **cu)
        say(f"improvement step recorded at {rec['at'][:19]}" + (" (harness or brief changed)" if before and now != before else "")
            + "; the benchmark and the recheck follow (their results are added to it; if this run is cut off, run `dig-a harness recheck "
            + slug + "`, never improve again)")
        bench = None
        if (h.get("benchmark") or {}).get("elements"):
            say("re-reading the benchmark tables with the method as it now stands …")
            try:
                bench = run_benchmark(slug, h, lib.who(a.by), skip_unchanged=True)
            except FolioError as e:        # whatever goes wrong with the benchmark must not lose the step
                bench = {"elements": 0, "figures": 0, "wrong": 0, "per": {}, "failed": [], "runs": {}, "busy": True,
                         "note": f"benchmark not run: {str(e)[:200]}"}
            hist = _bench_history(slug)
            prev = hist[:-1] if bench["figures"] else hist
            if bench.get("unchanged"):
                pass
            elif bench.get("busy"):
                say(f"{bench['note']}; the step is recorded without a score")
            elif not bench["figures"]:
                say("benchmark: nothing could be re-read (model service errors); no score recorded for this step — run `dig-a benchmark` again later")
            else:
                say(f"benchmark: {bench['wrong']} of {bench['figures']} figures differ ({bench['wrong'] / max(1, bench['figures']):.1%})"
                    + (f"; before this step {prev[-1]['wrong']} of {prev[-1]['figures']}" if prev else "; first measurement"))
        say("rechecking every accepted unit under the changed checks (units unchanged since they passed are not run again) …")
        r = recheck()
        log("improved_result", step_at=rec["at"], recheck={k: r[k] for k in ("units", "failing", "skipped", "run", "sec", "failed")}, benchmark=bench)
        if r["failing"]:
            say(f"{r['failing']} of {r['units']} accepted units no longer pass: they are listed above; settle them (or reopen them) before the next wave")
        say(f"improvement step complete; the next wave of {h['book'].get('wave', 4)} units may start")


def _require_judged(a, how: str) -> None:
    """R60: a step that keeps a change cites the judge run that found it useful (`--judged RUN`), or says why none was needed."""
    from . import runner
    if getattr(a, "not_judged_because", None):
        return
    rid = getattr(a, "judged", None)
    if not rid:
        raise FolioError("a step keeps changes only once they are judged useful overall, not ad hoc (R58, R60): run `" + how + "`, then "
                         "pass --judged RUN; or --not-judged-because \"why\" (e.g. nothing was changed)")
    v = runner.last_verdict(rid)
    if not v:
        raise FolioError(f"{rid} is not a judge run with a verdict (dig-a harness runs, or the run folder's verdict.json)")
    if v["verdict"] == "reject":
        raise FolioError(f"the judge rejected the change ({rid}): {v.get('summary', '')[:300]} — what instead: {v.get('what_instead', '')[:300]}")


def cmd_blobs(a):
    """The originals (library/blobs) kept in the store, so the project is self-contained (docs/online.md)."""
    from . import blobs as B
    if a.action == "status":
        rs = B.registered()
        for r in rs:
            say(f"{r['slug']:28} {'here' if r['here'] else 'linked' if r['linked'] else 'MISSING'}")
        say(f"{sum(r['here'] or r['linked'] for r in rs)} of {len(rs)} originals on this machine")
        return
    if not a.store:
        raise FolioError("say where the store is: dig-a blobs push|pull STORE (an rclone remote such as nc-csic:agents/dig-a-online "
                         "or r2:BUCKET, or a folder)")
    n = (B.push if a.action == "push" else B.pull)(a.store, say=say)
    say(", ".join(f"{k.replace('_', ' ')} {v}" for k, v in n.items()))


def cmd_pictures(a):
    """R62: the book's pictures (drawn forms, seals, symbols printed among the text or in cells), each with an id: list or check them."""
    from . import pictures as PX
    pages = sorted({p for x in (a.page or []) for part in x.split(",") for a0, _, b0 in [part.partition("-")]
                    for p in range(int(a0), int(b0 or a0) + 1)}) or None
    if a.register_cells:          # cells that are only ▣ (a forms table's drawn forms) and have a box: give them ids
        n = 0
        for el in all_elements(a.source, pages=pages):
            st = el.state()
            hand = pin.agent_boxes(el, st)
            idx = PX.index(el, st, migrate=True)          # earlier picture boxes get their ids here too
            for rid, cells in st["rows"].items():
                for col, v in cells.items():
                    if str(v or "").strip() == PX.PICTURE and (rid, col) in hand and not idx.get((rid, col)):
                        PX.add(el, rid, col, 0, hand[(rid, col)]["box"], lib.who(a.by), src="the cell's box")
                        n += 1
        say(f"{n} pictures in cells given ids")
    if a.check:
        probs = PX.check(a.source, pages, hashes=a.hashes)
        for p in probs[:60]:
            say("  " + p)
        say(f"{len(probs)} problems" + (" (crop hashes checked)" if a.hashes else ""))
        return 1 if probs else 0
    recs = [r for r in PX.register(a.source).values() if not pages or r["page"] in pages]
    for r in sorted(recs, key=lambda r: (r["page"], r["ref"], r["row"], r["k"])):
        say(f"{r['id']:12} {r['ref'].split('/', 1)[1]}/{r['row']}/{r['col']}{'' if r.get('whole') else f' ▣{r['k'] + 1}'}  box {r['box']}"
            + (f"  shows: {r['shows']}" if r.get("shows") else "") + (f"  = {r['corresponds']}" if r.get("corresponds") else ""))
    say(f"{len(recs)} pictures")


def cmd_over(a):
    """`dig-a over SCRIPT`: the script's each(el, st) over every element of the library, on all processors (src/diga/over.py)."""
    from . import over
    if not Path(a.script).is_file():
        raise FolioError(f"{a.script} is not a file: a Python script defining each(el, st), returning what it has to say of the element or None")
    books = [b.strip() for b in a.books.split(",") if b.strip()] if a.books else None
    res, info = over.run(str(Path(a.script).resolve()), books, a.kind, a.workers)
    out = a.out or str(Path(a.script).with_suffix(".results.jsonl"))
    over.write(res, out)
    say(f"{info['elements']} elements ({a.kind}) in {info['seconds']} s on {info['workers']} processes; {len(res)} said something: {out}")
    for book, t in over.totals(res).items():
        say(f"  {book}: " + ", ".join(f"{k} {v}" for k, v in t.items()))


def cmd_judge(a):
    """R60: an independent agent (a judge run, on Opus) says whether a proposed change is useful overall or ad hoc, and where it belongs."""
    from . import runner
    return runner.run_judge(a.paths, a.why or "", slug=a.book, change_file=a.change, dry_run=a.dry_run, say=say)


def cmd_project(a):
    """The project harness: every book's agents report what in dig-a got in their way (`harness:` lines);
    after enough book steps a project step is due, and no book hands out work until dig-a itself changed."""
    from . import harness as H
    if a.action == "run":          # R57: the project step (or a tool change, --task FILE) is a run dig-a launches, on Opus
        from . import runner
        return runner.run_project(task=a.task, note=a.note, dry_run=a.dry_run, say=say)
    steps, lines = H.project_since()
    if a.action == "status":
        g = H.project_gate()
        say(f"{steps} book improvement steps since the last project step (one is due every {H.PROJECT_EVERY}); {len(lines)} harness lines")
        say(g or "no project step due")
        # the last steps; older logs hold other events too (project_recheck, coordinator_item) with no 'what'
        for e in [e for e in H.project_events() if e.get("event") == "project_improved"][-3:]:
            say(f"  {e.get('at', '')[:16]}  {(e.get('what') or e.get('text') or '?')[:150]}")
        return
    if a.action == "feedback" and getattr(a, "add", None):
        e = lib.append_jsonl(H.project_log(), lambda ex: {"event": "coordinator_item", "at": lib.now(), "by": lib.who(a.by), "text": a.add})
        say(f"added to the next project step's list, marked 'from the coordinator': {e['text'][:120]}")
        return
    if a.action == "feedback":
        from . import progress as P
        Fs = [P.facts(b) for b in H.books()]
        # R42: did the last step move what it said it would?
        eff = P.step_effects(Fs)
        if eff:
            say("did the last project step move what it said it would (all books; the stretch before it against the stretch since):")
            for x in eff:
                if x.get("note"):
                    say(f"  {x['note']}")
                    continue
                say(f"  {x['metric']} (expected {x['expected']}): {P._fmt(x['before'], x['metric'])} -> {P._fmt(x['since'], x['metric'])}: "
                    f"{x['verdict']}, {x['against_expectation']} ({x['units_before']} units before, {x['units_since']} since)")
            say("")
        # R42: what to work on, ranked, so a project step needs no coordinator's candidate list
        items = P.ranked(Fs)
        if getattr(a, "json", False):
            print(json.dumps({"effects": eff, "ranked": items}, ensure_ascii=False, indent=1))
            return
        say(f"what to work on, ranked ({len(items)} items; requests, complaints by reports/books/age, reviewer causes, numbers worse or flat):")
        for i, x in enumerate(items[:getattr(a, "limit", None) or 25], 1):
            say(f"  {i:2}. [{x['score']:5.1f} {x['kind']}{' ' + x['id'] if x.get('id') else ''}] {x['text'][:220]}  — {x['why']}")
        say("")
        for slug in H.books():         # complaints a book step escalated because only dig-a itself can fix them
            for c in H.complaints(slug).values():
                if c["status"] == H.AWAITING:
                    say(f"[{slug} {c['id']} x{len(c['units'])} fix ready, awaiting refresh] {H.refresh_fix_line(slug, c['id'], next((k for k, v in H.comment_complaints(slug).items() if c['id'] in v), None))}")
                elif c["status"] == "open" and c["scope"] == "folio":
                    say(f"[{slug} {c['id']} x{len(c['units'])} open, needs dig-a{', RECURS after ' + ', '.join(c['recurs']) + ' was fixed' if c.get('recurs') else ''}] {H.claim_mark(c)}{c['text']}"
                        + (f" (check it: dig-a complaints {slug} --claim {c['id']} --verified \"how\" | --refuted \"why\")" if c.get("claim") == "unverified" else ""))
        # R34: reviewer comments counted with the complaints: a real error a reviewer found is a check that missed it
        tot = {"comments": 0, "caught": 0, "no_error": 0, "open": 0, "uncaused": 0}
        for slug in H.books():
            cc = H.comment_counts(slug)
            if not cc["comments"]:
                continue
            for k in tot:
                tot[k] += cc[k]
            cs = H.complaints(slug)
            say(f"[{slug} reviewer comments {cc['comments']}: caught a real error {cc['caught']}, no error {cc['no_error']}, open {cc['open']}, "
                f"no cause recorded {cc['uncaused']}]")
            for cid in cc["complaints"]:
                c = cs[cid]
                say(f"  [{slug} {cid} x{len(c['units'])} {c['status']}, from a comment, {c['scope']}] {c['text'][:200]}")
        if tot["comments"]:
            say(f"[all books: {tot['comments']} reviewer comments, {tot['caught']} caught a real error the checks missed, {tot['no_error']} no error, "
                f"{tot['open']} open, {tot['uncaused']} with no cause recorded]")
        for l in lines:         # R57: a line that says dig-a cannot do something is a claim until checked
            say(l + ("  [claim about dig-a: unverified until filed and checked]" if H.CLAIM_RX.search(l) else ""))
        if not lines:
            say("no harness lines since the last project step")
        return
    if a.action == "improve":
        if not (a.what and a.result):
            raise FolioError("--what and --result are required")
        _require_judged(a, "dig-a judge src docs --why \"…\"")
        last = next((e for e in reversed(H.project_events()) if e["event"] == "project_improved"), None)
        now = H.project_fingerprint()
        # a duplicate is the same step recorded again: no book step, no harness line AND dig-a unchanged since it.
        # Changes made by fix agents between steps (no book step in between) are new work and are recorded.
        if last and not lines and H.project_since()[0] == 0 and last.get("fingerprint") == now:
            raise FolioError(f"a project step was recorded at {last['at'][:16]} and nothing has come in since (no book step, "
                             "dig-a unchanged): not recording it twice")
        if lines and last and last.get("fingerprint") == now and not a.unchanged_because:
            raise FolioError(f"{len(lines)} harness lines since the last project step and dig-a (src/, docs/, tests/) has not changed: "
                             "change it, or say why not with --unchanged-because")
        from . import progress as P
        if not a.expects:
            raise FolioError("--expects is required: which progress numbers this step should move and which way, e.g. "
                             f"--expects \"first_error_vlm:down, min_per_unit:down\" (names: {', '.join(P.METRICS)}); "
                             "the next step's `project feedback` shows whether they moved")
        a.expects_parsed = [[m, d] for m, d in P.parse_expects(a.expects)]
        from . import refresh as R      # part C: how accepted units catch up with this step, refused like the tests
        prev_ck = next((e.get("checklist") for e in reversed(H.project_events()) if e.get("event") == "project_improved" and e.get("checklist")), None)
        a.catch_up = R.catch_up(a.refresh_item, a.no_refresh_because, project=True, last_checklist=prev_ck)
        with H.project_lock():
            _project_improve(a, H, lines, now)
        return


def _progress_baseline() -> dict | None:
    """The progress numbers over every book in the 24 hours before a project step, recorded with it (R42)."""
    try:
        from . import harness as H, progress as P
        import time as _t
        t = _t.time()
        return P.all_books_window([P.facts(b) for b in H.books()], t - 86400, t)
    except Exception:          # noqa: BLE001  (the step is recorded even if the numbers cannot be)
        return None


def _project_improve(a, H, lines, now):
    """Tests, then the step is recorded (`project_improved`), then every book is rechecked at once (each book's units in its own process,
    units unchanged since they passed skipped), and the result is added (`project_recheck`). Cut off after the record, the step stands."""
    import threading
    import time as _t
    root = Path(__file__).resolve().parents[2]
    say("running the tests …")
    t = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", str(root / "tests")], capture_output=True, text=True)
    if t.returncode:
        raise FolioError("the tests fail; a project step leaves them passing:\n" + t.stdout[-1500:])
    rec = lib.append_jsonl(H.project_log(), lambda ex: {"event": "project_improved", "at": lib.now(), "by": lib.who(a.by), "what": a.what,
                                                        "result": a.result, "fingerprint": now, "feedback": lines,
                                                        "unchanged_because": a.unchanged_because, "recheck": {"pending": True},
                                                        "expects": getattr(a, "expects_parsed", None), "baseline": _progress_baseline(),
                                                        **(getattr(a, "catch_up", None) or {}),
                                                        **({"run": os.environ["DIGA_RUN"]} if os.environ.get("DIGA_RUN") else {})})
    say(f"tests pass; project step recorded at {rec['at'][:19]}; books may hand out work again. Rechecking every book (in parallel; "
        "units unchanged since they passed are not run again) …")
    rechecked, t0, mu, slots = {}, _t.time(), threading.Lock(), threading.Semaphore(4)

    def one(slug):
        with slots:
            _one(slug)

    def _one(slug):
        proc = subprocess.Popen([sys.executable, "-m", "diga", "harness", "recheck", slug], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, cwd=root)
        out = []
        for line in proc.stdout:
            out.append(line.rstrip())
            if "no longer passes" in line or line.startswith("recheck:") or "Error" in line:
                with mu:
                    say(f"  {slug}: {line.rstrip()}")
        proc.wait()
        res = (out or ["?"])[-1]
        failing = [l for l in out if "no longer passes" in l]
        if failing:
            res += " | " + "; ".join(failing)[:600]
        with mu:
            rechecked[slug] = res
            say(f"{slug}: {res}  ({_t.time() - t0:.0f} s)")
    ths = [threading.Thread(target=one, args=(slug,)) for slug in H.books()]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    lib.append_jsonl(H.project_log(), lambda ex: {"event": "project_recheck", "at": lib.now(), "step_at": rec["at"], "recheck": rechecked,
                                                  "sec": round(_t.time() - t0)})
    say(f"project step complete: every book rechecked in {_t.time() - t0:.0f} s")


def cmd_complaints(a):
    """The complaints agents make in their `harness:` lines, filed and counted until fixed or rejected."""
    from . import harness as H
    slug = lib.source(a.source)["slug"]
    cs = H.complaints(slug)
    rid = os.environ.get("DIGA_RUN")      # R63: which run closed a complaint, so a comment's chain can name the step that took it
    log = lambda **e: lib.append_jsonl(H.complaints_path(slug), lambda ex: {"at": lib.now(), "by": lib.who(a.by), **e, **({"run": rid} if rid else {})})   # only writing needs a name
    if a.unfiled:
        filed = {e["unit"] for e in lib.read_jsonl(H.complaints_path(slug)) if e["event"] in ("new", "seen", "nothing")}
        for u, t in H.harness_lines(slug):
            if u not in filed:
                say(f"{u}: {t}")
        return
    if a.file:
        if a.same:
            if a.same not in cs:
                raise FolioError(f"no complaint {a.same}")
            log(event="seen", id=a.same, unit=a.file)
            say(f"{a.same} seen again in {a.file} ({len(cs[a.same]['units']) + 1} reports)")
        elif a.text:
            nums = [int(k[1:]) for k in cs if k[1:].isdigit()]
            cid = f"c{max(nums, default=0) + 1:03d}"      # by the highest id, not the count: ids must never repeat (Indisch c044 x3)
            # a cause already marked fixed (in any book) coming back: named with --recurs SLUG:cNNN, else found by its words
            rec = [x.strip() for x in (getattr(a, "recurs", None) or "").split(",") if x.strip()]
            for r in rec:
                bk, _, rid = r.rpartition(":")
                if rid not in H.complaints(bk or slug):
                    raise FolioError(f"--recurs {r}: no complaint {rid} in {bk or slug}")
            found = [] if rec else [f"{x['slug']}:{x['id']}" for x in H.recurs_of(a.text)[:4]]
            rec = [r if ":" in r else f"{slug}:{r}" for r in rec] + found
            log(event="new", id=cid, unit=a.file, text=a.text, scope={"dig-a": "folio", "diga": "folio"}.get(a.scope_new, a.scope_new) or "book",   # "folio" is the stored value (R54)
                **({"recurs": rec} if rec else {}))
            say(f"{cid} filed from {a.file}: {a.text[:100]}")
            if rec:
                say(f"  RECURS: the same cause was marked fixed before ({', '.join(rec)}{', found by its words' if found else ''}): "
                    "say in the fix why the earlier one did not hold")
        else:
            log(event="nothing", id="-", unit=a.file)
            say(f"{a.file}: its harness lines need no complaint (say why in the step's --result)")
        return
    if getattr(a, "claim", None):     # R57: a claim about dig-a, checked against its code and docs
        cid = a.claim
        if cid not in cs:
            raise FolioError(f"no complaint {cid}")
        if bool(a.verified) == bool(a.refuted):
            raise FolioError("say what checking it found: --verified \"how (code, docs, a command tried)\" or --refuted \"why\" [--in-part]")
        if a.in_part and not a.refuted:
            raise FolioError("--in-part goes with --refuted: the part that holds stays open")
        claim = "verified" if a.verified else ("refuted in part" if a.in_part else "refuted")
        log(event="claim", id=cid, claim=claim, how=a.verified or a.refuted)
        say(f"{cid}: the claim about dig-a is {claim}: {a.verified or a.refuted}")
        return
    for key, ev in (("fixed", "fixed"), ("rejected", "rejected"), ("reopen", "reopened"), ("awaiting_refresh", "awaiting_refresh")):
        cid = getattr(a, key)
        if cid:
            if cid not in cs:
                raise FolioError(f"no complaint {cid}")
            if ev != "reopened" and not a.how:
                raise FolioError("--how is required: what was changed, or why it is not a problem")
            log(event=ev, id=cid, how=a.how)
            say(f"{cid} {ev.replace('_', ' ')}" + (f": {a.how}" if a.how else ""))
            if ev == "awaiting_refresh":
                say("  " + H.refresh_fix_line(slug, cid, next((k for k, v in H.comment_complaints(slug).items() if cid in v), None), [slug]))
            return
    if a.scope:
        cid, scope = a.scope[0], {"dig-a": "folio", "diga": "folio"}.get(a.scope[1], a.scope[1])   # "folio" is the stored value (R54)
        log(event="scope", id=cid, scope=scope)
        say(f"{cid} is a {'dig-a' if scope == 'folio' else scope} complaint" + (" (the project step must handle it)" if scope == "folio" else ""))
        return
    shown = sorted(cs.values(), key=lambda c: (not H.is_open(c), -len(c["units"])))
    for c in shown:
        if H.is_open(c) or a.all:
            say(f"{c['id']}  {c['status']:8} x{len(c['units']):<3} {c['scope']:6} {H.claim_mark(c)}{c['text'][:140]}" + (f"   [{c['how'][:80]}]" if c["how"] else "")
                + (f"   RECURS ({', '.join(c['recurs'])} fixed before)" if c.get("recurs") else ""))
    uf = H.unfiled(slug)
    say(f"{sum(c['status'] == 'open' for c in cs.values())} open complaints of {len(cs)}; {len(uf)} reports not filed yet")


def benchmark_signature(slug, cfg) -> str:
    """What a benchmark score depends on: the tables listed and their settled content, the hint files' text, the reader's code and prompts,
    and the model. The same signature as the last score: re-reading would only measure the service's run-to-run spread."""
    import hashlib
    hsh = hashlib.sha1(json.dumps({k: cfg.get(k) for k in ("elements", "repeat")}, sort_keys=True).encode())
    for spec in cfg.get("elements", []):
        ref_s, _, hint_file = spec.partition("|")
        el = Element(Ref.parse(f"{slug}/{ref_s}"))
        if el.exists():
            hsh.update(pin.fingerprint(el.state()).encode())
        if hint_file and (lib.source_dir(slug) / hint_file).is_file():
            hsh.update((lib.source_dir(slug) / hint_file).read_bytes())
    hsh.update(Path(readers.__file__).read_bytes())
    hsh.update(os.environ.get("FOLIO_VLM_MODEL", "").encode())
    return hsh.hexdigest()[:16]


def run_benchmark(slug, h, by, quiet=False, repeat=None, skip_unchanged=False):
    """Re-read a book's benchmark tables with its current method and score them against the settled content.
    [benchmark] in harness.toml: elements = ["p295/t204", "p99/imp|hint-country-pages.txt", …] (an element, and
    optionally the hint file the book now uses for it). Each is read with the box of its first reading.
    Returns {"elements": n, "figures": total, "wrong": w, "per": {ref: [wrong, total]}}; kept in benchmark.jsonl."""
    cfg = h.get("benchmark") or {}
    import time
    # wall-time limit: with several books sharing the service a step sat on "read 1/2" for 30 minutes to 2 hours;
    # past max_minutes (default 20) the benchmark stops and the step records "benchmark not run: service busy"
    sig = benchmark_signature(slug, cfg)
    last = (_bench_history(slug) or [{}])[-1]
    if skip_unchanged and last.get("sig") == sig and last.get("figures") and last.get("scoring") == BENCH_SCORING:
        if not quiet:
            say(f"benchmark: nothing it depends on changed since the score of {last['at'][:16]} (tables, hints, reader, model): not re-read; "
                f"that score stands ({last['wrong']} of {last['figures']}). `dig-a benchmark {slug}` re-reads anyway")
        return {**{k: last.get(k) for k in ("elements", "figures", "wrong", "per", "failed", "runs")}, "unchanged": True, "sig": sig, "busy": False}
    limit = float(cfg.get("max_minutes", 20)) * 60
    readers.DEADLINE = time.monotonic() + limit if limit > 0 else None
    try:
        return _run_benchmark(slug, cfg, by, quiet, repeat, sig)
    finally:
        readers.DEADLINE = None


def _fig_tokens(cells) -> list[str]:
    """The figures of a line's cells as digit strings (keys and stars left out), as `_figures_wrong` compares them."""
    out = []
    for v in cells:
        v = re.sub(r"(?<![\d.,])\d{1,2}\)|\*", " ", str(v or ""))
        out += [re.sub(r"\D", "", t) for t in re.findall(r"\d[\d.,\u202f ]*\d|\d", v)]
    return [t for t in out if t]


def _present_share(st, cols, rcols, rrows) -> float | None:
    """The share of the settled figures found anywhere in a reading (as a multiset, lines ignored): near 0 for an empty or unreadable
    answer, near 1 for a reading whose figures are all there even when its lines are shifted."""
    from collections import Counter
    truth = Counter(t for r in st["rows"].values() for t in _fig_tokens(r.get(c) for c in cols))
    if not truth:
        return None
    ids = [c["id"] for c in rcols][1:]
    got = Counter(t for r in rrows for t in _fig_tokens(r["cells"].get(c) for c in ids))
    return sum((truth & got).values()) / sum(truth.values())


class _model_env:
    """Read with another model for a while (reading-trial --model)."""

    def __init__(self, model):
        self.model, self.old = model, None

    def __enter__(self):
        if self.model:
            self.old = os.environ.get("FOLIO_VLM_MODEL")
            os.environ["FOLIO_VLM_MODEL"] = self.model

    def __exit__(self, *exc):
        if self.model:
            if self.old is None:
                os.environ.pop("FOLIO_VLM_MODEL", None)
            else:
                os.environ["FOLIO_VLM_MODEL"] = self.old


def _bench_read(slug, el, st, box, hint, ccols, model=None) -> dict:
    """One benchmark read of a table: {"wrong", "present"} or {"wrong": None, "error"}; ServiceBusy/ServiceFailing go up."""
    try:
        with _model_env(model):
            cols, rows, _m, _ = readers.read("vlm", slug, el.ref.page, st["kind"], box, hint)
    except (readers.ServiceBusy, readers.ServiceFailing):
        raise
    except FolioError as e:
        return {"wrong": None, "error": str(e)[:200]}
    return {"wrong": _figures_wrong(st, {"columns": cols, "rows": rows}, ccols), "present": _present_share(st, ccols, cols, rows)}


def bench_table(slug, el, st, box, hint, runs: int, model=None, say_=None) -> dict:
    """Read one benchmark table `runs` times and score it robustly (R43): a degenerate read (none, empty, rows shifted, or far more wrong
    than the other read: progress.bad_run) is retried once and left out; the score is the better of two good reads, or the median of
    three or more. Returns {"runs": [wrong…], "flags": [why or None…], "score", "total"} (all reads kept, the bad ones flagged)."""
    from . import progress as P
    ccols = [c["id"] for c in st["columns"]][1:]
    total = sum(1 for r in st["rows"].values() for c in ccols if re.search(r"\d", r.get(c) or ""))
    reads = []
    for k in range(runs):
        if say_:
            say_(f"read {k + 1}/{runs}")
        reads.append(_bench_read(slug, el, st, box, hint, ccols, model))

    def flags():
        ws = [r["wrong"] for r in reads]
        return [P.bad_run(r["wrong"], ws[:i] + ws[i + 1:], total, r.get("present")) for i, r in enumerate(reads)]
    fl = flags()
    if any(fl):                    # one retry for a degenerate read (French p110/imp: 195 against 2)
        if say_:
            say_(f"a degenerate read ({next(f for f in fl if f)}): reading once more")
        reads.append(_bench_read(slug, el, st, box, hint, ccols, model))
        fl = flags()
    good = [r["wrong"] for r, f in zip(reads, fl) if not f and r["wrong"] is not None]
    every = [r["wrong"] for r in reads if r["wrong"] is not None]
    score = P.robust(good) if good else P.robust(every)
    return {"runs": [r["wrong"] for r in reads], "flags": fl, "score": score, "total": total, "all_degenerate": not good and bool(every)}


BENCH_SCORING = "robust-v1"      # per table: degenerate reads retried once and left out; better of two, median of three (project step 15)


def _run_benchmark(slug, cfg, by, quiet, repeat, sig=None):
    per, tw, tt, spread, flags, means = {}, 0, 0, {}, {}, 0
    busy = False
    for spec in cfg.get("elements", []):
        ref_s, _, hint_file = spec.partition("|")
        el = Element(Ref.parse(f"{slug}/{ref_s}"))
        if not el.exists():
            continue
        st = el.state()
        first = next((el.reading(e["reading"]) for e in el.events() if e["event"] == "reading"), None)
        box = (first or {}).get("box") or el.reading(st["base"]).get("box")
        hint = (lib.source_dir(slug) / hint_file).read_text().strip() if hint_file else None
        # the same table read twice with nothing changed differed 1.5% vs 5.9% (Indisch step 17), and one broken read turned a 21 into
        # 115 (French p110/imp): read each table several times, leave degenerate reads out, keep the better of two
        runs = repeat or cfg.get("repeat", 2)
        n = len(per) + 1
        try:
            r = bench_table(slug, el, st, box, hint, runs, say_=None if quiet else
                            (lambda m: say(f"  benchmark table {n}/{len(cfg.get('elements', []))}: {ref_s}, {m} …")))
        except readers.ServiceBusy:
            busy = "service busy"
            break
        except readers.ServiceFailing:      # every retry failed (French wave 19: repeated 500s): stop, do not try the other tables
            busy = "service failing"
            break
        if r["score"] is None:
            per[ref_s] = ["failed", "no reading"]
            continue
        spread[ref_s] = r["runs"]
        flags[ref_s] = r["flags"]
        per[ref_s] = [r["score"], r["total"]]
        tw, tt = tw + r["score"], tt + r["total"]
        good = [w for w in r["runs"] if w is not None]
        means += round(sum(good) / len(good)) if good else 0
        if not quiet:
            say(f"  {ref_s:28} {r['score']:4} of {r['total']:5} figures differ from the settled content ({r['score'] / max(1, r['total']):.1%})"
                + f"   runs: {', '.join('–' if w is None else str(w) for w in r['runs'])}"
                + "".join(f"  [read {i + 1}: {f}]" for i, f in enumerate(r["flags"]) if f))
    failed = [r for r, v in per.items() if v and v[0] == "failed"]
    res = {"elements": len(per) - len(failed), "figures": tt, "wrong": tw, "robust": tw, "mean_wrong": means, "scoring": BENCH_SCORING,
           "per": per, "failed": failed, "runs": spread, "flags": flags, "sig": sig}
    if busy:       # a partial score is not comparable with the history: not recorded
        if not quiet:
            say(f"benchmark not run: {busy}; run `dig-a benchmark` again when the service answers")
        return {"elements": 0, "figures": 0, "wrong": 0, "per": {}, "failed": [], "runs": {}, "busy": True, "note": f"benchmark not run: {busy}"}
    if failed and not quiet:
        say(f"  {len(failed)} of {len(per)} benchmark tables could not be read (model service errors): this is no score for them")
    if tt:          # a run in which nothing could be read is not a measurement (Indisch step 16 recorded 0 of 0)
        lib.append_jsonl(lib.source_dir(slug) / "benchmark.jsonl", lambda ex: {"at": lib.now(), "by": by, **res})
    return res


def _bench_history(slug) -> list[dict]:
    """The book's benchmark scores, trials left out."""
    return [e for e in lib.read_jsonl(lib.source_dir(slug) / "benchmark.jsonl") if not e.get("trial")]


READING_IDEAS = [
    "a hint line for what this layout's reads get wrong most (e.g. 'one printed line per row; never merge two lines')",
    "a tighter or wider box (--box pad:-10 / pad:15), or the whole page (--box page)",
    "another model on the gateway (--model …)",
    "a prompt note on figures: dots and commas as printed, dashes kept, footnote keys apart",
    "the column names given in the hint (from the settled table), so the read keeps the column count",
    "the book's notes.md trimmed or rewritten (the reader is given its first 6000 characters)",
]


def _trial_box(box, spec):
    if not spec:
        return box
    if spec == "page":
        return None
    m = re.fullmatch(r"pad:(-?\d+(?:\.\d+)?)", spec)
    if not m:
        raise FolioError("--box: 'page' (the whole page) or 'pad:N' (permille added round each table's box; negative shrinks)")
    if not box:             # Mappas c037: a valid pad:15 was answered with the message about the spec
        raise FolioError(f"--box {spec}: a benchmark table has no box of its own to pad (read from the whole page); use --box page, "
                         "or give the table a box (its region: dig-a layout)")
    d = float(m.group(1))
    return [max(0, box[0] - d), max(0, box[1] - d), min(1000, box[2] + d), min(1000, box[3] + d)]


def cmd_reading_trial(a):
    """R43: try one change to how a book's pages are read on its benchmark tables, against the current method read the same number of
    times, and keep it only if it beats the baseline by more than the benchmark's own noise. Recorded as a trial (benchmark.jsonl and
    method/experiments.toml), never as the book's score."""
    from . import harness as H, progress as P
    slug = lib.source(a.source)["slug"]
    h = H.load(slug)
    cfg = h.get("benchmark") or {}
    if a.ideas:
        say("ideas for a reading change (or your own):")
        for i in READING_IDEAS:
            say(f"  - {i}")
        return
    if not cfg.get("elements"):
        raise FolioError(f"{slug} has no [benchmark] elements in harness.toml: list 3-4 settled tables of different layouts first")
    if not a.change:
        raise FolioError("--change \"…\" is required: what is tried, in a few words (dig-a reading-trial BOOK --ideas lists some)")
    if not (a.hint or a.prompt_note or a.box or a.model or a.markup):
        raise FolioError("say what changes: --hint FILE, --prompt-note TEXT, --box pad:N|page, --model NAME or --markup")
    new_hint = None
    if a.hint:
        hp = Path(a.hint) if Path(a.hint).is_file() else lib.source_dir(slug) / a.hint
        if not hp.is_file():
            raise FolioError(f"--hint {a.hint}: no such file (a path, or a file in the book's folder)")
        new_hint = hp.read_text().strip()
    specs = [x for x in cfg["elements"] if not a.tables or x.partition("|")[0] in a.tables]
    if not specs:
        raise FolioError(f"--tables names none of the benchmark tables: {', '.join(x.partition('|')[0] for x in cfg['elements'])}")
    runs = a.repeat or cfg.get("repeat", 2)
    import time
    limit = float(cfg.get("max_minutes", 20)) * 60 * 2
    readers.DEADLINE = time.monotonic() + limit if limit > 0 else None
    per, base_t, trial_t, figs = {}, 0, 0, 0
    try:
        for spec in specs:
            ref_s, _, hint_file = spec.partition("|")
            el = Element(Ref.parse(f"{slug}/{ref_s}"))
            if not el.exists():
                continue
            st = el.state()
            first = next((el.reading(e["reading"]) for e in el.events() if e["event"] == "reading"), None)
            box = (first or {}).get("box") or el.reading(st["base"]).get("box")
            hint = (lib.source_dir(slug) / hint_file).read_text().strip() if hint_file else None
            t_hint = new_hint if new_hint is not None else hint
            if a.prompt_note:
                t_hint = ((t_hint or "") + "\n" + a.prompt_note).strip()
            say(f"  {ref_s}: baseline, {runs} reads …")
            b = bench_table(slug, el, st, box, hint, runs)
            say(f"  {ref_s}: with the change, {runs} reads …")
            with readers.markup_on(bool(a.markup)):        # R53: the trial arm asks for the printed formatting as markup
                t = bench_table(slug, el, st, _trial_box(box, a.box), t_hint, runs, model=a.model)
            per[ref_s] = {"baseline": b["runs"], "baseline_flags": b["flags"], "trial": t["runs"], "trial_flags": t["flags"],
                          "baseline_score": b["score"], "trial_score": t["score"], "total": b["total"]}
            if b["score"] is None or t["score"] is None:
                say(f"  {ref_s}: no score ({'baseline' if b['score'] is None else 'trial'} could not be read): left out")
                continue
            base_t, trial_t, figs = base_t + b["score"], trial_t + t["score"], figs + b["total"]
            say(f"  {ref_s:28} baseline {b['score']} (runs {b['runs']}), trial {t['score']} (runs {t['runs']}) of {b['total']}")
    except (readers.ServiceBusy, readers.ServiceFailing) as e:
        raise FolioError(f"reading trial not finished: {e}; nothing recorded, run it again when the service answers")
    finally:
        readers.DEADLINE = None
    if not figs:
        raise FolioError("no table could be scored in both arms: nothing recorded")
    nz = P.benchmark_noise(slug)
    noise = max(2, round(nz["noise"] * figs / nz["figures"])) if nz else max(2, round(0.01 * figs))
    d = base_t - trial_t
    verdict = "better" if d > noise else "worse" if -d > noise else "no measured difference"
    kept = verdict == "better"
    opts = {k: v for k, v in (("hint", a.hint), ("prompt_note", a.prompt_note), ("box", a.box), ("model", a.model), ("markup", a.markup)) if v}
    rec = lib.append_jsonl(lib.source_dir(slug) / "benchmark.jsonl", lambda ex: {
        "at": lib.now(), "by": lib.who(a.by), "trial": True, "change": a.change, "options": opts, "repeat": runs, "scoring": BENCH_SCORING,
        "figures": figs, "baseline": base_t, "trial_wrong": trial_t, "wrong": trial_t, "noise": noise, "noise_from": "history" if nz else "1% default",
        "verdict": verdict, "kept": kept, "per": per})
    key = "reading_trial_" + rec["at"][:16].replace("-", "").replace(":", "").replace("T", "_")
    toml = (f"[{key}]\nwhat = {json.dumps('reading trial: ' + a.change)}\n"
            f"trial = {json.dumps(f'{len(per)} benchmark tables, {runs} reads per arm, scored robustly (better of two, degenerate reads retried); options {opts}')}\n"
            f"result = {json.dumps(f'{verdict}: {trial_t} figures wrong against {base_t} for the current method, of {figs}; noise ±{noise}' + ('; keep it: make it the method (hint file, box, brief)' if kept else '; not kept'))}\n"
            f"kept = {'true' if kept else 'false'}\nby = {json.dumps(lib.who(a.by))}\n")
    _append_toml(lib.source_dir(slug) / "method" / "experiments.toml", toml)
    say(f"{slug}: with the change {trial_t} of {figs} figures wrong, the current method {base_t} (noise ±{noise}): {verdict}"
        + ("; KEEP it: make it the book's method (hint file in [benchmark] and the brief)" if kept else "; not kept"))
    say(f"recorded as a trial in benchmark.jsonl and method/experiments.toml [{key}] (not the book's score)")


def cmd_benchmark(a):
    """Re-read the book's benchmark tables with its current method; print the score and the history."""
    from . import harness as H
    slug = lib.source(a.source)["slug"]
    h = H.load(slug)
    if not (h.get("benchmark") or {}).get("elements"):
        raise FolioError(f"{slug} has no [benchmark] elements in harness.toml: list 3-4 settled tables of different layouts")
    if not a.history:
        r = run_benchmark(slug, h, lib.who(a.by))
        if r.get("busy"):
            return
        say(f"{slug}: {r['wrong']} of {r['figures']} figures differ ({r['wrong'] / max(1, r['figures']):.1%}) over {r['elements']} tables")
    from . import progress as P
    for e in lib.read_jsonl(lib.source_dir(slug) / "benchmark.jsonl")[-12:]:
        if e.get("trial"):
            say(f"  {e['at'][:16]}  trial: {e.get('change', '')[:70]}: {e.get('trial_wrong')} against {e.get('baseline')} of {e['figures']} "
                f"(noise ±{e.get('noise')}): {e.get('verdict')}")
            continue
        rb = P.robust_total(e)
        say(f"  {e['at'][:16]}  {e['wrong']:4} of {e['figures']:5} ({e['wrong'] / max(1, e['figures']):.1%})"
            + ("  [robust]" if e.get("scoring") else f"  [mean of runs; robust {rb}]" if rb is not None and rb != e["wrong"] else ""))
    n = P.benchmark_noise(slug)
    if n:
        say(f"noise: ±{n['noise']} of {n['figures']} figures ({n['noise_share']:.1%}), from {n['records']} scores; a trial must beat its baseline by more")


def cmd_progress(a):
    """R42: is dig-a improving, per book, per day or per wave (docs/harness.md "Progress"); rebuilt from the logs, written to library/progress.jsonl."""
    from . import harness as H, progress as P
    books = [lib.source(a.source)["slug"]] if a.source else H.books()
    since = P.ts(a.since + ("T00:00:00+00:00" if len(a.since) == 10 else "")) if a.since else None
    out = P.build(None if not a.source else books, since=since, write=not a.source and since is None)
    rows = [r for r in out["rows"] if r["book"] in books and r["bin"] == a.by]
    if a.json:
        print(json.dumps({**out, "rows": rows}, ensure_ascii=False, indent=1))
        return
    for l in P.table_lines(rows, steps=a.steps):
        say(l)
    say("")
    for b, n in out["benchmark_noise"].items():
        if b in books:
            say(f"benchmark noise {b}: ±{n['noise']} of {n['figures']} figures ({n['noise_share']:.1%}; 90th percentile of the change between "
                f"consecutive scores, {n['records']} scores, best-of-two per table; median {n['robust_median']:g}, range {n['robust_min']}-{n['robust_max']})")
    for b in books:             # R44: what older work lacks today, to drive down
        g = P.legacy_gaps(b)
        say(f"legacy gaps {b}: {g['no_structure']} of {g['tables']} done units' tables without printed structure; "
            f"{g['pages_unpinned']} pages not pinned or pinned by older code" + (f" ({g['pages_never_pinned']} never, {g['pages_pin_outdated']} out of date)" if "pages_never_pinned" in g else ""))
    for b in books:             # R51: accepted units up to date with today's system, and what a refresh costs against a first read
        try:
            from . import refresh as R
            n, c = R.summary(R.book(b)), R.costs(b)
        except Exception as e:     # noqa: BLE001  (a line never fails the table)
            say(f"refresh {b}: not computed ({type(e).__name__}: {e})")
            continue
        say(f"refresh {b}: {n['up_to_date']} of {n['units']} accepted units up to date, {n['stale']} stale ({n['items']} items, {n['mechanical']} mechanical); "
            f"{c['refreshes']} refreshes" + (f", median {c['min_refresh']} min against {c['min_first']} min a first read" if c["refreshes"] else "")
            + (f", ${c['usd_refresh']} against ${c['usd_first']}" if c["refresh_cost_rows"] else ""))
    say("columns: units done; min/u, $/u medians per unit; 1st err: figures wrong in first readings judged against settled content "
        "(model only / all readers; /N figures judged); chk%: unit-time corrections a check pointed at; recheck, review: settled values changed "
        "after acceptance by a recheck's doubt or a reviewer's comment; doubts/u, held/u at the bin's end per done unit; pin, struct: done "
        "units' tables pinned at their version, with a recorded header; no-str, unpin: the same as counts of tables lacking them (legacy gaps); bench: the benchmark score standing at the bin's end")
    if not a.source and since is None:
        say(f"written to {lib.home() / 'progress.jsonl'}")


def cmd_lessons(a):
    """What every book learned: the lesson lines of its briefs and the results of its experiments, searchable,
    so one book's agents can see how another handled spreads, boxes, clipped digits… (they test, never copy)."""
    import tomllib
    rx = re.compile(a.pattern, re.I) if a.pattern else None
    n = 0
    for d in sorted((lib.home() / "sources").glob("*/source.json")):
        slug = d.parent.name
        if a.book and slug != a.book:
            continue
        hits = []
        for b in sorted(d.parent.glob("brief-*.txt")):
            for line in b.read_text().splitlines():
                if line.startswith("- ") and (not rx or rx.search(line)):
                    hits.append(f"  brief  {line[2:220]}")
        e = d.parent / "method" / "experiments.toml"
        if e.exists():
            try:
                exps = tomllib.loads(e.read_text())
            except tomllib.TOMLDecodeError:
                exps = {}
            for name, x in exps.items():
                if isinstance(x, dict) and x.get("result"):
                    text = f"{name}: {x.get('idea', x.get('question', ''))} -> {x['result']}"
                    if not rx or rx.search(text):
                        hits.append(f"  trial  {text[:260]}")
        if hits:
            say(f"{slug}:")
            for h in hits[:a.limit]:
                say(h)
            if len(hits) > a.limit:
                say(f"  … {len(hits) - a.limit} more (narrow the pattern, or --limit)")
            n += len(hits)
    say(f"{n} lessons and trial results" + (f" matching '{a.pattern}'" if a.pattern else "") + ". Each was learned on one book: test it on yours before adopting it.")


def _append_toml(target: Path, text: str) -> None:
    """Append TOML to a method file under a lock, and only if the whole file still parses afterwards."""
    import fcntl, tomllib
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "a+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        before = f.read()
        after = before.rstrip() + "\n\n" + text.strip() + "\n"
        try:
            tomllib.loads(after)
        except tomllib.TOMLDecodeError as e:
            raise FolioError(f"not appended: the file would not parse ({e}); a table name may already exist, or the text is not TOML")
        f.seek(0)
        f.truncate()
        f.write(after)


def cmd_record(a):
    """Append to one of a book's method files without losing another agent's edit: under a lock,
    and only if the whole file still parses afterwards."""
    slug = lib.source(a.source)["slug"]
    rel = re.sub(rf"^(?:.*?/)?(?:library/)?sources/{re.escape(slug)}/", "", a.file)     # a repo path (library/sources/<book>/method/x.toml) names the same file
    if Path(rel).is_absolute():
        raise FolioError(f"{a.file} is outside {slug}'s folder: give a path inside it, e.g. method/experiments.toml")
    a.file = rel
    target = lib.source_dir(slug) / a.file
    if target.suffix != ".toml" or ".." in a.file:
        raise FolioError("records go to a .toml file inside the source folder, e.g. method/experiments.toml")
    text = Path(a.text_file).read_text() if a.text_file else a.text
    _append_toml(target, text)
    say(f"appended to {target}")


def cmd_left_out(a):
    """Say that printed lines on some pages are left out of every element on purpose, without editing book.toml by hand:
    one `left_out` entry in method/left-out.toml, appended under the same lock as `dig-a record`. The harness waives
    the 'lines no element holds' check on exactly these pages."""
    import json
    slug = lib.source(a.source)["slug"]
    why = (a.why or "").strip()
    if len(why) < 15:
        raise FolioError("--why \"…\" says what the lines are and where they are held, or why they are not content (at least a sentence)")
    pages = []
    for part in re.split(r"[,\s]+", a.pages.strip()):
        m = re.fullmatch(r"(?:pdf|p)?(\d+)(?:[-–](\d+))?", part)
        if not m:
            raise FolioError(f"pages '{a.pages}': give pdf pages as 362 or 362,363 or 350-353")
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        pages += list(range(lo, hi + 1))
    n = lib.source(slug).get("pdf_pages")
    bad = [p for p in pages if p < 1 or (n and p > n)]
    if bad:
        raise FolioError(f"pdf pages {bad} are outside the book ({n} pages)")
    pages = sorted(set(pages))
    spec = ", ".join(map(str, pages)) if len(pages) < 6 or pages != list(range(pages[0], pages[-1] + 1)) else f"{pages[0]}-{pages[-1]}"
    target = lib.source_dir(slug) / "method" / "left-out.toml"
    name = f"left_out_pdf_{re.sub(r'[^0-9]+', '_', spec).strip('_')}"
    import tomllib
    have = tomllib.loads(target.read_text()) if target.exists() else {}
    k, unique = 2, name
    while unique in have:
        unique, k = f"{name}_{k}", k + 1
    _append_toml(target, f"[{unique}]\nleft_out = [{json.dumps(f'pdf {spec}: {why}', ensure_ascii=False)}]")
    say(f"left out on pdf {spec}: recorded in {target} as [{unique}]; the harness no longer asks for these pages' unheld lines")


def cmd_review(a):
    from . import review
    slugs = [lib.source(a.source)["slug"]] if a.source else [d.parent.name for d in sorted((lib.home() / "sources").glob("*/source.json"))]
    if a.out:
        Path(a.out).write_text(review.page(slugs, static=True, everything=a.all), encoding="utf-8")
        say(f"wrote {a.out}")
        return
    review.serve(slugs, lib.who(a.by), a.port, a.all)


def cmd_viewer(a):
    from . import viewer
    viewer.serve(a.port, a.host, agents=getattr(a, "agents", False))


def cmd_library(a):
    """The library's shared copy (docs/library.md): push or pull books as archives; list what is shared."""
    from . import libsync
    if a.action != "list" and (os.environ.get("DIGA_RUN") or os.environ.get("FOLIO_RUN")):
        raise FolioError("dig-a library push and pull replace whole books: not inside a harness run (the coordinator or the maintainer runs them)")
    if a.action == "at":
        if not a.books:
            say(f"this library pushes to: {libsync.configured() or 'nowhere (dig-a library at FOLDER|REMOTE:path)'}")
            return 0
        say(f"this library now pushes its books by itself to {a.books[0]} ({libsync.set_at(a.books[0])})")
        return 0
    if a.action == "list":
        rows = libsync.listing(a.at)
        for r in rows:
            say(f"{r['book']:30s} {str(r['files'] or ''):>6} files {r['mb']:7.1f} MB  pushed by {r['by']} at {str(r['at'])[:16]}   here: {r['here']}")
        if not rows:
            say("nothing shared yet")
        return 0
    if a.action == "push":
        if a.shared:
            libsync.push_shared(a.at, say=say)
        books = a.books or ([] if a.shared else None)
        if books is None:
            raise FolioError("name the books to push (dig-a library push BOOK ...), or --shared")
        libsync.push(books, a.at, by=a.by or "", force=a.force, say=say)
        return 0
    if a.action == "pull":
        if a.shared:
            libsync.pull_shared(a.at, say=say)
        if a.books or not a.shared:
            libsync.pull(a.books, a.at, force=a.force, say=say)
        return 0
    raise FolioError("push, pull or list")


def cmd_publish(a):
    """The viewer online (R31, docs/online.md): a static site, its function, and the image tree for a Nextcloud folder."""
    from . import online
    books = online.parse_books(a.books)
    if not books:
        raise FolioError("no book with anything read to publish")
    store = rec = None
    if a.live:          # R100: pull what the reviewers wrote online, then publish, deploy and push the store, in one go
        from . import live
        if not a.r2_bucket:
            raise FolioError("--live needs the store: --r2-bucket BUCKET")
        site = Path(a.out) / "site"
        if not site.is_dir():
            raise FolioError(f"{site} does not exist yet: publish once without --live and deploy it by hand (docs/online.md)")
        store = live.R2(a.r2_bucket, site)
        rec = live.reconcile(store, Path(a.out), list(books), say=say, dry=a.dry_run)
        if a.dry_run:
            live.upload(store, Path(a.out) / "cloud", rec["listed"], rec["only_online"], say=say, dry=True)
            say("dry run: nothing imported, published, deployed or uploaded (the upload count is of the store tree as it was last written)")
            return
    p = online.Publisher(Path(a.out), force=a.force, images=a.images, image_url=a.image_url, function=a.function,
                         all_pages=a.all_pages, no_images=a.no_images, say=say, project=a.project, r2_bucket=a.r2_bucket)
    n = p.run(books)
    if store:
        live.deploy(Path(a.out) / "site", say=say)
        live.upload(store, Path(a.out) / "cloud", rec["listed"], rec["only_online"], say=say)
    if a.live and not a.dry_run:        # every book published goes to the shared library too (only what changed is sent)
        from . import libsync
        for b in n["books"]:
            libsync.auto_push(b, say=say)
    say(f"published {', '.join(n['books'])} in {n['seconds']} s: elements {n['elements']} written, {n['elements_kept']} unchanged; "
        f"pages {n['pages']} written, {n['pages_kept']} unchanged; images {n['images']} pages rendered, {n['images_kept']} unchanged; "
        f"{n['removed']} gone; {n['bytes_json'] // 1024} KB of JSON and {n['bytes_img'] // 1024} KB of images written")
    say(f"site: {Path(a.out) / 'site'} (deploy it, docs/online.md)   store tree: {Path(a.out) / 'cloud'} "
        + (f"(copy it into the R2 bucket {a.r2_bucket}: rclone copy {Path(a.out) / 'cloud'} r2:{a.r2_bucket})" if a.r2_bucket
           else "(copy or sync it into the Nextcloud folder)"))


def cmd_reviews(a):
    """Reviewers' writes from the online viewer: pull them into the books; make a user's password hash or a session key."""
    import secrets
    from . import online
    if a.action == "user":
        if not a.name or not online._USER.fullmatch(a.name):
            raise FolioError("name a user: lower case letters, digits, . _ - (up to 32)")
        pw = a.password or secrets.token_urlsafe(15)
        say(f"{a.name}:{online.hash_password(pw)}")
        if not a.password:          # on stderr, so `>> users.txt` keeps only the line the function reads
            print(f"# password for {a.name} (give it to them; it is not kept anywhere): {pw}", file=sys.stderr)
        return
    if a.action == "secret":
        say(secrets.token_urlsafe(36))
        return
    if bool(a.source_dir) == bool(a.webdav):
        raise FolioError("say where the review files are: --from DIR (a copy of the Nextcloud folder) or --webdav URL")
    store = online.Store(a.source_dir, a.webdav)
    slugs = [lib.source(s)["slug"] for s in a.books] if a.books else None
    n = online.pull(store, slugs, by=lib.who(a.by) if (a.by or os.environ.get("FOLIO_BY")) else "dig-a reviews pull", dry=a.dry_run, say=say)
    say(f"{'would import' if a.dry_run else 'imported'}: {n['comments']} comments, {n['fixes']} proposed fixes, {n['doubts']} doubts raised, "
        f"{n['events']} answers/edits/sends, {n['settled']} figures settled, {n['cancelled']} settles taken back, {n['skipped']} skipped (recorded with the reason), {n['waiting']} waiting, {n['already']} imported before")


def cmd_comments(a):
    """Comments a person left in the viewer: list them with a brief for an agent, or answer and close one."""
    from . import viewer
    if getattr(a, "work", False):      # R63: the comments worker, in the foreground (the coordinator's tool, not gated)
        from . import commentwork
        w = commentwork.Worker(every=a.every, say=say)
        say(f"comments worker: every {w.every:g} s, a comments run for each book with comments sent to agents and no run going "
            "(one run per book at a time; Ctrl-C to stop)")
        try:
            w.loop(ticks=1 if a.once else None)
        except KeyboardInterrupt:
            say("comments worker stopped (runs already started go on)")
        return
    if a.queued:        # sent to an agent from the viewer and not answered since: what the worker hands out
        from . import commentwork, runner
        slug = lib.source(a.source)["slug"] if a.source else None
        cs = viewer.queued(slug)
        cfg = runner.config()
        stuck = [c for s in ([slug] if slug else sorted({p.parent.name for p in (lib.home() / "sources").glob("*/comments.jsonl")}))
                 for c in viewer.comments(s, open_only=True) if c.get("needs")]
        for s in sorted({c["slug"] for c in cs + stuck}):
            commentwork.with_states(s, [c for c in cs + stuck if c["slug"] == s])
        if a.json:
            print(json.dumps([{k: c.get(k) for k in ("slug", "id", "page", "ref", "target", "targets", "by", "at", "sent", "sent_by", "text", "brief", "state")}
                              for c in cs + stuck], ensure_ascii=False, indent=1))
            return
        wk = commentwork.worker_status()
        if not cs:
            say("no comment waiting for an agent")
        elif not wk["alive"]:
            say("no comments worker is running: nothing takes these until one starts (dig-a comments --work, or dig-a viewer --agents)")
        for c in cs:
            say(f"== {c['slug']} {c['id']}, sent {str(c.get('sent'))[:16]} by {c.get('sent_by')}: {c['state']['text']}")
            say(c["brief"])
            say("")
        for c in stuck:
            say(f"== {c['slug']} {c['id']}: NEEDS THE COORDINATOR (run {c['needs'].get('run') or '-'}): {c['needs'].get('why')}")
            say(f"   look at the run (dig-a harness runs {c['slug']}), then send it again (dig-a comments {c['slug']} --send {c['id']}) or answer it")
        return
    if getattr(a, "uncaused", False):       # R34: comments answered before the rule, with no cause recorded
        from . import harness as H
        n = 0
        for slug in ([lib.source(a.source)["slug"]] if a.source else H.books()):
            for c in H.uncaused_comments(slug):
                n += 1
                say(f"== {slug} {c['id']} (page {c.get('page')}, {c.get('by')}, {str(c.get('at'))[:10]}; {'open' if c['open'] else 'closed'}): {' '.join(str(c.get('text')).split())[:300]}")
                for x in c["answers"]:
                    say(f"  > {x['by']} {x['at'][:16]}: {' '.join(str(x['text']).split())[:300]}")
                say(f"  record its cause: dig-a comments {slug} --cause-of {c['id']} --cause cNNN   (a complaint filed for the error the checks "
                    f"missed: dig-a complaints {slug} --file UNIT --text \"comment {c['id']}: …\")   or   --no-error \"why\"")
        say(f"{n} answered comments with no cause recorded" if n else "every answered comment has a cause recorded")
        return
    if not a.source:
        raise FolioError("name a book (only --queued, --uncaused and --work look at every book)")
    slug = lib.source(a.source)["slug"]
    if getattr(a, "send", None):          # R63: (again) to agents; clears "needs the coordinator"; the maintainer's OK of an online send
        if os.environ.get("DIGA_RUN"):
            raise FolioError("a run does not send comments to agents: answer them, and say in the report what should run next")
        try:
            c = viewer.answer_comment(slug, a.send, None, lib.who(a.by), "send")
        except viewer.Bad as e:
            raise lib.FolioError(str(e))
        say(f"{c['id']} sent to agents: the comments worker takes it with the book's next comments run")
        return
    try:
        if getattr(a, "cause_of", None):     # R34: give an answered comment its cause, without writing to the reviewer again
            from . import harness as H
            if getattr(a, "reach", None) and not (a.cause or a.no_error):     # R44: only the reach, for a cause already recorded
                H.record_reach(slug, a.cause_of, a.reach, a.by, elsewhere=getattr(a, "elsewhere", None))
                say(f"{a.cause_of}: reach recorded: {a.reach}" + (f", on {a.elsewhere} other pages" if getattr(a, "elsewhere", None) is not None else ""))
                return
            if a.cause:
                cs = H.complaints(slug)
                bad = [x for x in a.cause.replace(",", " ").split() if x not in cs]
                if bad:
                    raise FolioError(f"no complaint {', '.join(bad)} in {slug}")
                cause = {"complaint": a.cause.replace(",", " ").split()}
            elif a.no_error:
                cause = {"no_error": a.no_error}
            else:
                raise FolioError("--cause-of needs --cause cNNN (the complaint filed for it) or --no-error \"why\"")
            viewer.answer_comment(slug, a.cause_of, None, lib.who(a.by), "cause", cause)
            if getattr(a, "reach", None):
                H.record_reach(slug, a.cause_of, a.reach, a.by, elsewhere=getattr(a, "elsewhere", None))
            say(f"{a.cause_of}: cause recorded: " + (f"complaint {', '.join(cause['complaint'])}" if cause.get("complaint") else f"no error ({cause['no_error']})"))
            return
        if a.answer:
            # R34: a comment that found a real error means the checks missed it; its answer records why: a complaint filed with the
            # comment's id, or that it reported no error on the page
            from . import harness as H
            named = H.comment_complaints(slug).get(a.answer)
            if a.cause:
                cs = H.complaints(slug)
                bad = [x for x in a.cause.replace(",", " ").split() if x not in cs]
                if bad:
                    raise FolioError(f"no complaint {', '.join(bad)} in {slug}: file it first (dig-a complaints {slug} --file UNIT --text \"comment {a.answer}: …\")")
                cause = {"complaint": a.cause.replace(",", " ").split()}
            elif a.no_error:
                cause = {"no_error": a.no_error}
            elif named:
                cause = {"complaint": named}
            else:
                raise FolioError(f"{a.answer}: say what caused it. If the reviewer found a real error, the checks missed it: file why "
                                 f"(dig-a complaints {slug} --file UNIT --text \"comment {a.answer}: why no check caught it\"), then answer "
                                 f"(the complaint is found by the comment id, or name it with --cause cNNN). If the page had no error "
                                 f"(a question, a remark on a tool, the print is as read), answer with --no-error \"why\"")
            # R44: how far the cause reaches (cell, table, book, project); asked for unless a diga-scoped complaint says project
            reach, defaulted = getattr(a, "reach", None), False
            if cause.get("complaint") and not reach and H.comment_reach(slug, a.answer, cause)["reach"] is None:
                reach, defaulted = "cell", True        # kinder than a refusal; said below, and widened with --cause-of cNNN --reach
            c = viewer.answer_comment(slug, a.answer, a.text, lib.who(a.by), "close" if a.close else "answer", cause)
            if reach:
                H.record_reach(slug, a.answer, reach, a.by, default=defaulted, elsewhere=getattr(a, "elsewhere", None))
            r = H.comment_reach(slug, a.answer, cause)
            say(f"{c['id']}: answered{' and closed' if a.close else ''}; cause: "
                + (f"complaint {', '.join(cause['complaint'])}" if cause.get("complaint") else f"no error ({cause['no_error']})")
                + (f"; reach: {r['reach']}" + (f" ({r['how']})" if r["how"] != "recorded" else "") if r["reach"] else ""))
            if defaulted:
                say(f"reach taken as 'cell' (none given). If the same thing holds on other tables, in the whole book or in every book (a legacy gap, "
                    f"a tool fault), count the other cases and widen it: dig-a comments {slug} --cause-of {a.answer} --reach table|book|project")
            if r["reach"] == "project":
                say("project reach: `harness next` in every book now points at it, and `project feedback` ranks it with each book's count")
            return
        cs = viewer.comments(slug, a.page, open_only=not a.all)
    except viewer.Bad as e:
        raise lib.FolioError(str(e))
    if not cs:
        say("no open comment" if not a.all else "no comment")
    for c in cs:
        say(("" if c["open"] else "[closed] ") + c["brief"])
        for x in c["answers"]:
            say(f"  > {x['by']} {x['at'][:16]}: {x['text']}")
        say("")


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
    from . import settles
    from .element import with_restored
    shown = with_restored(st, el)          # R92: a cell other print settles is exported with its value; the status says what the print shows
    from . import repeats
    shown = {**shown, **{k: v for k, v in repeats.with_values(shown, el).items() if k in ("rows", "repeated")}}   # R94: a repeat mark, with the value it stands for
    out.write_text(_tidy_csv(shown, pinned), encoding="utf-8")
    side = pin.load(el, st) if ref.version is None else None
    if side and side["stale"]:
        side = None
    boxes = {(c["row"], c["col"]): c for c in side["cells"]} if side else {}
    status_rows = [["_ref", "column", "status", "_box", "_box_how"]]       # _box: x0 y0 x1 y1 in permille of the page, where pinned (dig-a pin)
    for rid in st["rows"]:
        for c in [x["id"] for x in st["columns"]]:
            iss = [i for i in st["issues"].values() if i.get("row") == rid and i.get("col") == c]
            rep = shown["repeated"].get((rid, c)) if (rid, c) not in shown["restored"] and not any(i["open"] for i in iss) else None
            if rep:          # a cell other print settles, or one with an open doubt, says that first
                status = (f"mark '{rep['mark']}' in the print: stands for this value, says {rep['said']}" if rep.get("said")
                          else f"repeat mark '{rep['mark']}' in the print: " + ("read against the value of " if rep.get("part") else "the value of ") + rep["from"] if rep["from"]
                          else f"repeat mark '{rep['mark']}' in the print, not settled (it may stand for " + " or ".join(repr(e) for e in rep["either"]) + "): exported as printed" if rep.get("either")
                          else f"repeat mark '{rep['mark']}' in the print with nothing it can be read against in this table: exported as printed")
            elif (rid, c) in shown["restored"]:
                status = (f"restored from evidence dig-a checked (the print shows '{shown['printed'][(rid, c)]}'): "
                          + "; ".join(settles.say(x) for x in shown["restored"][(rid, c)]["settles"]))
            elif any(i["open"] for i in iss):
                sug = next((str(i["use"]) for i in iss if i["open"] and i.get("use") not in (None, "")), None)
                status = "open doubt" + (f" (suggested: {sug}; no evidence checked, the cell is exported as printed)" if sug
                                         else " (suggestion given)" if any(i.get("decision") for i in iss if i["open"]) else "")
            elif (rid, c) in st["corrected"]:
                status = "corrected after a look at the page"
            elif iss:
                status = "doubted, then confirmed as printed"
            else:
                status = "as read"
            pb = boxes.get((rid, c))
            status_rows.append([f"{pinned}/{rid}", c, status, " ".join(f"{v:.1f}" for v in pb["box"]) if pb else "", (pb["how"] if pb else "")])
    import csv as _csv
    with open(str(out) + ".status.csv", "w", newline="", encoding="utf-8") as f:
        _csv.writer(f).writerows(status_rows)
    s = lib.source(ref.slug)
    lib.write_json(Path(str(out) + ".folio.json"), {
        "element": str(el.ref), "version": st["version"], "source_sha256": s["sha256"], "base_reading": st["base"],
        "pdf_page": el.ref.page, "printed_page": printed_label(ref.slug, el.ref.page), "exported": lib.now(),
        "open_issues_at_export": sorted(i["id"] for i in st["issues"].values() if i["open"]),
        "pin": ({"version": side["version"], "engines": side["engines"], "skew": side["skew"], "pitch": side["pitch"], "counts": side["counts"],
                 "note": "each cell's _box in the .status.csv is where it is printed on the page (permille); a place to look, not proof"} if side else None),
        "how_to_trace": "each row's _ref plus '/<column>' names a cell: dig-a trace <_ref>/<column>",
        "forms": {"csv": f"{out.name}: derived (tidy): one line per row, one column per leaf; the printed header, row roles and spans are not in it"
                         + (" except as the marker columns _role (recorded roles) and _spans (a value printed across columns: written once, in the "
                            "column the grid holds it in, and NOT a value of that column alone)" if structure.has_structure(st) else "")
                         + ("; a line with role head (column heads printed in the body) is not a line of it: the lines under it carry its _ref "
                            "as _head and its texts as _heads, their column heads" if structure.head_rows(st) else ""),
                  "faithful": "this file, under 'faithful': the table as printed (header cells and tree, row roles, spans). Tidy tables for use "
                              "are a later, separate step with its own provenance (docs/faithful.md)"},
        "faithful": structure.faithful(st)})
    say(f"wrote {out} ({len(st['rows'])} rows), {out}.folio.json and {out}.status.csv (how each cell was settled)",
        f"  every row carries _ref = {pinned}/<row>; a cell is <_ref>/<column>. Later: dig-a stale {out}")


def _tidy_csv(st: dict, pinned: str) -> str:
    """The flat CSV of an export: derived (tidy). With a recorded structure it carries two marker columns: _role (the recorded
    role, blank where none is recorded) and _spans ('cg_brut..cg_net centre @cg_brut': the value written once in the @ column is
    printed across those columns, not resolved to one; '… rows r007..r009': printed once for those lines; 'total under r007' on
    a line below: its blank cell is covered by the value held on r007). A line with role head (column heads printed in the body)
    is no data record: it is left out, and each line under it, down to the next head line, carries _head (the head line's _ref)
    and _heads ('c01=1933-34; c02=1934-35': its texts, the column heads of that line)."""
    if not structure.has_structure(st):
        return to_csv(st, pinned)
    import csv as _csv
    import io as _io
    buf = _io.StringIO()
    w = _csv.writer(buf, lineterminator="\n")
    cols = [c["id"] for c in st["columns"]]
    up = structure.under_head(st)          # a head line printed in the body: no data record; the lines under it name it and carry its texts
    w.writerow(["_ref"] + cols + ["_role", "_spans"] + (["_head", "_heads"] if up else []))
    under = structure.below(st)
    for rid, cells in st["rows"].items():
        role = st["roles"].get(rid) or {}
        if role.get("role") == "head":
            continue
        spans = "; ".join(f"{structure.span_text(sp['cols'])}{' ' + sp['align'] if sp.get('align') else ''} @{sp['anchor']}"
                          + (f" rows {rid}..{sp['down'][-1]}" if sp.get("down") else "") for sp in st["spans"].get(rid, []))
        spans = "; ".join(x for x in [spans] + [f"{structure.span_text(sp['cols'])} under {a}" for (r, c), (a, sp) in under.items()
                                               if r == rid and c == sp["cols"][0]] if x)
        h = up.get(rid)
        heads = ([f"{pinned}/{h}", "; ".join(f"{c}={' '.join(str(st['rows'][h].get(c) or '').split())}" for c in cols
                                            if str(st["rows"][h].get(c) or "").strip())] if h else ["", ""]) if up else []
        w.writerow([f"{pinned}/{rid}"] + [cells.get(c, "") for c in cols] + [(role.get("role") or "") + (" wide" if role.get("wide") else ""), spans] + heads)
    return buf.getvalue()


TABLE_NO = re.compile(r"\b(?:TABLE|TABLEAU|TABEL|TABELLA|TABELLE|CUADRO|QUADRO|MAPPA)\s+(?:N[o°º]\.?\s*)?([0-9]+[A-Za-z]?|[IVXLC]+)\b", re.I)


def which_table(el: Element) -> str | None:
    """The printed table an element belongs to, to tell a continuation from another table with the same column ids (iia-1938-39 c027:
    p412-415, Table 114, got the head of Table 113 on p410-411; their columns are c01..c10 alike): the map item it is part of when
    that is a table, else the number printed in its page's head ('TABLEAU 114 (à suivre)', 'TABLE 114.': the same table). None when
    neither says."""
    from . import items as I
    pt = I.part_of(el)
    if pt and pt.get("item"):
        m = I.items(el.ref.slug).get(pt["item"]) or {}
        if m.get("kind") == "table":
            return f"item {pt['item']}"
    for other in ("head", "hd"):
        oel = Element(Ref(el.ref.slug, el.ref.page, other))
        if oel.exists() and not oel.state().get("retired"):
            for cells in list(oel.state()["rows"].values())[:8]:
                m = TABLE_NO.search(" ".join(v for v in cells.values() if v))
                if m:
                    return f"table {m.group(1).upper()}"
    return None


def same_head(el: Element, st: dict) -> Element | None:
    """The nearest table of the book (by page) with the same column ids and a recorded header: its head is printed again on a
    continuation page or the other half of a page. One of the same printed table (which_table) comes first, nearest of those; another
    table's head is offered only when none of its own has one (c027). None when there is none."""
    ids = [c["id"] for c in st["columns"]]
    if len(ids) < 3:
        return None         # 'label, value' says nothing about the head printed over it
    found = []
    for o in all_elements(el.ref.slug):
        if str(o.ref) == str(el.ref) or abs(o.ref.page - el.ref.page) > 40:
            continue
        ost = o.state()
        if ost["kind"] != "table" or ost.get("retired") or not ost["header"] or [c["id"] for c in ost["columns"]] != ids:
            continue
        found.append(o)
    if not found:
        return None
    mine = which_table(el)
    def key(o):
        theirs = which_table(o) if mine else None
        return (0 if mine and theirs == mine else 1, abs(o.ref.page - el.ref.page))
    return min(found, key=key)


def propose_structure(el: Element, st: dict) -> None:
    """Print a structure file proposed for an element (structure --propose)."""
    side = pin.load(el, st)
    if side and not side.get("stale") and pin.hull(side):
        try:            # the vertical rules of the table, for spans: a figure printed across a rule
            side["rules_x"] = pin.rules_x(el.ref.slug, el.ref.page, pin.hull(side))
        except Exception:
            side["rules_x"] = []
    if True:
        hints = []
        reasons = []
        for e in el.events():          # printed heads an agent wrote into a rename's reason
            if e["event"] == "rename" and e.get("reason") and e["reason"] not in reasons:
                reasons.append(e["reason"])
                hints.append(f"rename reason: {e['reason'][:200]}")
        for other in ("head", "hd"):     # the page's head element often holds the column heads as text
            oel = Element(Ref(el.ref.slug, el.ref.page, other))
            if oel.exists() and not oel.state().get("retired"):
                ost = oel.state()
                for rid, cells in list(ost["rows"].items())[:30]:
                    hints.append(f"{other}/{rid}: " + " | ".join(v for v in cells.values() if v)[:160])
        try:
            printed = pin.read_head(el, st)
        except Exception as e:          # a proposal never fails for want of a head reading
            printed = {"cells": [], "why": f"reading the head failed ({type(e).__name__}: {e})"}
        head = printed
        # c027: a donor of the same printed table first. Another table's head is still offered, said and with the head read from the
        # print beside it when the words disagree: refusing it was measured on IIA 1938-39 and FAO 1952 (4 refusals, 3 of them lost a
        # right head: FAO crop tables print one head for every crop)
        donor = same_head(el, st)
        if printed.get("cells") and not donor:
            # c113: a head read from OCR garbage is not proposed; it is said, and the head is drafted from the column ids instead
            rel = structure.head_reliability(printed["cells"], structure.book_vocab(el.ref.slug))
            if rel["words"] >= 3 and rel["share"] is not None and rel["share"] < structure.HEAD_RELIABLE:
                head = {"cells": [], "why": f"UNRELIABLE: only {rel['known']} of {rel['words']} words read above the table are words this book "
                                            f"prints in its heads ({', '.join(rel['odd'][:8])} …): OCR garbage, so it is not proposed. Write the "
                                            f"head from the print (the page's head element, listed as hints, often holds it)"}
                for h in printed["cells"]:
                    hints.append(f"(unreliable read) {structure.format_header_line(h)}")
        if donor:       # a continuation page, or the other half of a page: the same columns with a header recorded (Indisch c089),
            # offered only when its words and columns match the words printed above this table's first row (Mulhall p62: same ids,
            # another head; project step 14)
            # Every donor cell the print does not spell is marked CHECK with what the page reads there; when the words disagree overall
            # the head read from the page is listed too. Not refused outright: on 240 tables with a recorded head and a donor (Mulhall,
            # Indisch, French), refusing on the words lost 283 right cells of 292 on the 17 tables it refused (the head read from the
            # print is weak on staggered and bilingual heads; the donor was right 95% of cells)
            dcells = donor.state()["header"]
            ag = structure.head_agrees(dcells, printed.get("cells") or [])
            mine, theirs = which_table(el), which_table(donor)
            other = bool(mine and theirs and mine != theirs)        # another printed table whose words match: offered, said
            head = {"cells": [dict(h) for h in dcells], "lines": structure.header_depth(dcells), "from": str(donor.ref), "agrees": ag["why"],
                    "unseen": ag.get("unseen") or {}, **({"other_table": f"{theirs}; this is {mine}"} if other else {})}
            if not ag["ok"]:
                head.update(refused=ag["why"], printed=printed.get("cells") or [])
        for line in structure.propose(el, st, side, hints[:40], head):
            say(line)


def cmd_structure(a):
    """The printed structure of a table: show it, propose it for an element that has none (migration), or apply a file."""
    ref0 = Ref.parse(a.ref)
    if ref0.page is None or getattr(a, "backfill", False):       # R1: what is left to backfill in the book's done units
        from . import harness as H
        b = H.structure_backfill(ref0.slug)
        say(f"{ref0.slug}: {b['tables']} tables of done units: {b['recorded']} recorded, {b['said_none']} said to have no head; "
            f"{len(b['todo'])} to backfill")
        for uid, e in b["todo"][:a.limit]:
            say(f"  {uid:12} {e.ref}   dig-a structure {e.ref} --propose > s.txt; check it against the page; dig-a structure {e.ref} --apply s.txt --seen \"…\"")
        if len(b["todo"]) > a.limit:
            say(f"  … {len(b['todo']) - a.limit} more (--limit N)")
        return
    el = Element(ref0).must_exist()
    st = el.state()
    if a.propose:          # writes nothing: no --by needed (c113)
        propose_structure(el, st)
        return
    by = lib.who(a.by) if (a.apply or a.by) else None
    if a.apply:
        if not a.seen:
            raise FolioError("--apply needs --seen: what the page shows (one look at the page for the whole structure)")
        spec = structure.parse_structure(Path(a.apply).read_text(encoding="utf-8"), st)
        # all or none: check every line against the content before writing any event
        if spec["header"] is not None:
            bad = structure.check_header(spec["header"], st["columns"])
            if bad:
                raise FolioError("; ".join(bad))
        for rid, cols, align, anchor, down in spec["spans"]:
            if len(cols) < 2 and not down:
                raise FolioError(f"span {rid} {cols[0]}: a span covers two or more columns, or two or more lines ('through rNNN')")
            structure.span_anchor(st, rid, cols, anchor, down)
        n = 0
        if spec["header"] is not None:
            el.set_header(spec["header"], by, reason=f"structure --apply {Path(a.apply).name}: {a.seen}")
            n += 1
        for rid, role, wide in spec["roles"]:
            if (st["roles"].get(rid) or {}).get("role") != role or bool((st["roles"].get(rid) or {}).get("wide")) != wide:
                el.set_role(rid, role, by, wide, reason=a.seen)
                n += 1
        for rid, col in spec["nospans"]:
            el.clear_span(rid, col, by, a.seen)
            n += 1
        for rid, cols, align, anchor, down in spec["spans"]:
            have = next((x for x in el.state()["spans"].get(rid, []) if x["cols"] == cols), None)
            if have and have.get("align") == align and (anchor is None or have["anchor"] == anchor) and (have.get("down") or []) == down:
                continue
            if have:
                el.clear_span(rid, cols[0], by, a.seen)
            el.set_span(rid, cols, by, a.seen, align, anchor, down=down)
            n += 1
        st = el.state()
        say(f"{el.ref}: {n} structure events written: {len(st['header'])} header cells, {len(st['roles'])} recorded roles, "
            f"{sum(len(v) for v in st['spans'].values())} spans. dig-a show {el.ref} prints the printed form; dig-a check uses them")
        return
    lines = structure.summary_lines(st)
    if not lines:
        say(f"{el.ref}: no printed structure recorded (header, roles, spans). dig-a structure {el.ref} --propose suggests one")
        return
    for problem in structure.check_header(st["header"], st["columns"]):
        say(f"# header: {problem}")
    for line in lines:
        say(line)
    rl = structure.roles(st)
    inferred = {}
    for v in rl.values():
        if not v["recorded"]:
            inferred[v["role"]] = inferred.get(v["role"], 0) + 1
    say(f"# {len(st['roles'])} rows with a recorded role; inferred for the others: " + (", ".join(f"{k} {v}" for k, v in sorted(inferred.items())) or "none"))


def cmd_role(a):
    ref = Ref.parse(a.ref)
    el = Element(ref).must_exist()
    if not ref.row:
        raise FolioError("give the row: dig-a role SLUG/pN/ELEMENT/rNNN --as total")
    rows = list(el.state()["rows"])
    run = rows[rows.index(ref.row):rows.index(a.through) + 1] if a.through and ref.row in rows and a.through in rows else [ref.row]
    if a.through and len(run) == 1 and a.through != ref.row:
        raise FolioError(f"--through {a.through}: no such row after {ref.row}")
    role = None if a.role == "-" else a.role
    for r in run:
        el.set_role(r, role, lib.who(a.by), a.wide, a.reason)
    say(f"{el.ref}: {len(run)} row{'s' if len(run) > 1 else ''} " + (f"recorded as {role}{' (label across the width)' if a.wide else ''}" if role else "with no recorded role (inferred again)"))


def cmd_span(a):
    ref = Ref.parse(a.ref)
    el = Element(ref).must_exist()
    if not (ref.row and ref.col):
        raise FolioError("give a cell: dig-a span SLUG/pN/ELEMENT/rNNN/FIRST --to LAST --seen …")
    by = lib.who(a.by)
    if a.clear:
        el.clear_span(ref.row, ref.col, by, a.seen, a.reason)
        say(f"{el.ref}/{ref.row}: span over {ref.col} cleared")
        return
    if not a.to and not a.down:
        raise FolioError("--to LAST: the last column the value is printed across; --down ROW: the last line it is printed down to")
    st = el.state()
    cols = structure.col_range(st["columns"], f"{ref.col}..{a.to or ref.col}")
    down = structure.rows_down(st, ref.row, a.down) if a.down else None
    ev = el.set_span(ref.row, cols, by, a.seen, structure.ALIGN.get((a.align or "").lower()), None, a.reason, down=down)
    say(f"{el.ref}/{ref.row}: one printed value '{el.state()['rows'][ref.row].get(ev['anchor'])}' across {structure.span_text(cols)}"
        + (f" and down through {down[-1]} ({len(down) + 1} lines)" if down else "")
        + f"{' (' + structure.ALIGN.get(a.align.lower(), a.align) + ')' if a.align else ''}, held in {ref.row}/{ev['anchor']}")


def cmd_header(a):
    el = Element(Ref.parse(a.ref)).must_exist()
    st = el.state()
    by = lib.who(a.by)
    if getattr(a, "none", None):
        had = bool(st["header"])
        el._append("header_none", by, reason=a.none)
        say(f"{el.ref}: recorded that the print has no column head ({a.none})" + ("; the head recorded before is cleared" if had else ""))
        return
    for line in a.set or []:
        el.header_cell(structure.parse_header_line(line, st["columns"]), by, reason=a.reason)
    for line in a.remove or []:
        if "=" not in line:
            raise FolioError("--remove '^N = first..last' (the text may be left out)")
        el.header_cell(structure.parse_header_line(line, st["columns"]), by, remove=True, reason=a.reason)
    st = el.state()
    for line in sorted(structure.format_header_line(h) for h in st["header"]):
        say(line)
    say(f"# {len(st['header'])} header cells; dig-a show {el.ref} prints them over the columns")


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
        say(f"  refresh with: dig-a export {side['element']} --out {f}")
    sys.exit(worst)


def cmd_render(a):
    s = lib.source(a.source)
    slug, sdir = s["slug"], lib.source_dir(a.source)
    L = [f"# {(s['facts'].get('title') or {}).get('value') or slug}", "",
         f"`{slug}` · sha256 `{s['sha256']}` · {s['pdf_pages']} pdf pages · obtained from: {s['obtained_from']}", "",
         "_Generated by `dig-a render`; do not edit. The record is the event logs under `pages/`._", "", "## Facts", ""]
    L += [f"- **{k}**: {f['value']} — _basis: {f['basis']}_" for k, f in s["facts"].items()] or ["- none recorded"]
    L += ["", "## Map", "", "| | what | printed | pdf | basis |", "|---|---|---|---|---|"]
    L += [f"| {m['kind']} {m.get('label') or ''} | {m['title']} | {m.get('printed_page') or ''} | {', '.join(map(str, m.get('pdf_pages') or []))} | {m['basis']} |"
          for m in lib.read_map(slug)]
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
    p = argparse.ArgumentParser(prog="dig-a", description=__doc__)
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
    BOX = A("--box", nargs="+", metavar="X0 Y0 X1 Y1", help="a region, in permille of the page, or region:N[+PAD] (dig-a layout)")
    READER = A("--reader", help="textlayer, ocr, vlm or vlm:PROVIDER[:MODEL] (dig-a readers)")
    HINT = A("--hint", help="something the reader should know about this page")
    WHY = A("--why", metavar="CODE[,CODE]", help="R45: why (what is wrong on the print), from `dig-a reasons`; 'other' when none fits, with the text saying it")
    EVID = A("--evidence", metavar="CODE[,CODE]", help="R45: what the value rests on, from `dig-a reasons`; 'no-support' when nothing does")

    cmd("add", cmd_add, "register a PDF", A("file"), A("--slug"), A("--from", dest="source", required=True, help="where the file came from"),
        A("--link", action="store_true", help="link to the file instead of copying it into the library"), by=True)
    cmd("sources", cmd_sources, "list sources")
    cmd("library", cmd_library, "the library's shared copy (Nextcloud): push or pull books as archives, list them (docs/library.md)",
        A("action", choices=["push", "pull", "list", "at"]), A("books", nargs="*", help="book slugs (pull with none: every shared book)"),
        A("--at", help="the shared place: a folder (a synced Nextcloud folder) or an rclone REMOTE:path (or DIGA_LIBRARY_AT)"),
        A("--shared", action="store_true", help="also the library's own files: readers.toml, progress, project log, answers"),
        A("--force", action="store_true", help="push over someone else's newer push, or pull over unpushed work here (kept in .replaced/)"),
        by=True)
    cmd("readers", cmd_readers, "the ways of reading a page that are set up here")
    cmd("status", cmd_status, "what is known and read of a source", SRC)
    cmd("fact", cmd_fact, "record a bibliographic fact with its basis", SRC, A("field"), A("value"), A("--basis", required=True), by=True)
    cmd("numbers", cmd_numbers, "how the book prints its figures: thousands and decimal marks, a sign splitting a figure in parts (R80)", SRC,
        A("values", nargs="*", help="printed strings to read with the book's format"), A("--page", type=int, help="count a pdf page's cells read"),
        A("--set", metavar="JSON", help='declare it: {"decimal": ",", "thousands": ["."], "parts": [{"mark": "$", "radix": 1000}], "none": ["—"], "by_rate": "truncated", "parens": "value"}'),
        A("--basis", help="with --set: what on which pages shows it"), A("--max", type=int, default=20),
        A("--rates", metavar="CELL=BASE*RATE", help="measure how the book cuts a figure computed by a printed rate (truncated or rounded) on "
          "its clear cells, before declaring \"by_rate\": column ids of its tables, RATE a column printing the rate on its lines or a rate (20%%)"),
        by=True)
    cmd("anchor", cmd_anchor, "record that a pdf page carries a printed page number", SRC, A("--pdf-page", type=int, required=True),
        A("--printed", required=True), A("--seen", required=True), by=True)
    cmd("map", cmd_map, "what the book holds and where", SRC, A("--grep"),
        A("--for", dest="for_", metavar="REF", help="R110: the map entries a doubt's row label or table name point at, on other pages, "
          "with what is read there: where print that would settle it may be"))
    cmd("waits", cmd_waits, "R110: open doubts that wait on print elsewhere in the book, and which come back now that it is read", SRC,
        A("--unit"), A("--said", action="store_true", help="doubts whose words say another place would settle them, with no place recorded"),
        A("--backfill", action="store_true", help="record the place where the words name exactly one unread pdf page (with --write)"),
        A("--write", action="store_true"), A("--json", action="store_true"), by=True)
    cmd("map-add", cmd_map_add, "add to the map (an item: an entry, article, table, section, or page furniture; R61)", SRC,
        A("--kind", default="table"), A("--label"), A("--title", required=True),
        A("--printed"), A("--pdf-pages", type=int, nargs="*"), A("--basis", required=True),
        A("--parent", metavar="mNNN", help="the item this one sits in (an entry in its section)"), by=True)
    cmd("map-set", cmd_map_set, "R61: change an item of the map: its parent (--parent mNNN), more pdf pages (--add-pages), its title, "
        "its pdf pages as a whole (--pages), its kind (--kind)",
        SRC, A("item", metavar="mNNN"), A("--parent", metavar="mNNN"), A("--no-parent", action="store_true"),
        A("--add-pages", type=int, nargs="+", metavar="PDF"), A("--title"),
        A("--pages", "--pdf-pages", dest="pdf_pages", type=int, nargs="+", metavar="PDF", help="the item's pdf pages, all of them: a "
          "page left out is taken from the item (refused while an element or rows on it are part of the item, named; and for a page "
          "outside the book)"),
        A("--kind", help="the item's kind (a bookmark mapped as a section that is a table: --kind table)"),
        A("--same-as", metavar="mMMM", help="drop this item as the duplicate of mMMM (needs --reason): the map and every command "
          "skip it from then on, and what was part of it or sat in it is shown in mMMM; its history stays"),
        A("--reason", help="with --same-as: why it is the same item"),
        A("--drop", metavar="WHY", help="drop this item, saying why (refused while items sit in it or elements are part of it: "
          "then --same-as)"), by=True)
    cmd("part", cmd_part, "R61: which item (map entry) an element is part of, and its role in it; without --of, show it",
        REF, A("--of", metavar="mNNN", help="the item"), A("--as", dest="role", help="its role: text, forms, sources, caption, head…"),
        A("--continues-from", type=int, metavar="PDF", help="the item began on that pdf page"),
        A("--continues-on", type=int, metavar="PDF", help="the item goes on at that pdf page"),
        A("--none", action="store_true", help="part of no item (with --rows: those rows back in the element's own item)"),
        A("--rows", metavar="r001-r004[,r010]", help="rows of the element, not the whole element, are the part (a block of a table: "
          "one good, one country); ranges in row order; a row is in one such item at most"),
        A("--rows-from-roles", metavar="ROLE", help="one item per block of rows, each beginning at a row with this role and running to "
          "the next; titled by that row's words; needs --kind, sits in --parent (default: the element's item)"),
        A("--kind", help="with --rows-from-roles: the kind of each new item"),
        A("--parent", metavar="mNNN", help="with --rows-from-roles: the item the new items sit in"),
        A("--title-col", metavar="COL", help="with --rows-from-roles: the column whose text titles each item (default: the row's words)"),
        A("--basis", help="with --rows-from-roles: the basis recorded on each new item"),
        A("--dry-run", action="store_true", help="with --rows-from-roles: list what it would make, record nothing"), by=True)
    cmd("ocr", cmd_ocr, "word boxes of pages (paddle tiled on the GPU, rapid on the CPU), stored for dig-a pin; --rough: line OCR of a scan for searching", SRC,
        A("pages", nargs="+", help="750, 748-750, 1,5,9 (or the older: first last)"), A("--engine", help="paddle, rapid or paddle,rapid (default: the book's word_ocr, else both)"),
        A("--force", action="store_true", help="run again over pages already stored"), A("--rough", action="store_true", help="the older line OCR of a scan for dig-a find, not word boxes"), A("--dpi", type=int), A("--workers", type=int, default=4))
    cmd("layout", cmd_layout, "region boxes of pages from a layout model (advice: nothing applies them); read from one with --box region:N", SRC,
        A("pages", nargs="+"), A("--model", default="v3", help="v3 (PP-DocLayoutV3), v2, plus-l, l"), A("--force", action="store_true"))
    cmd("pin", cmd_pin, "give each settled cell of a table its box on the page (page or element ref), or one cell a box by hand", REF,
        A("--engine"), A("--ocr", action="store_true", help="run dig-a ocr on the page first"), A("--status", action="store_true", help="show the stored pin, change nothing"), A("--faults", action="store_true", help="list what hand-in would refuse about the boxes of this element or page (missing, far too small or too large, outside the row or column, not looked at); change nothing"),
        A("--list", action="store_true", help="list the figures no word confirms"), BOX, A("--clear", action="store_true", help="take a hand box back"),
        A("--auto", action="store_true", help="with ROW/COL: a hand box placed from the traced cells of its row (height) and column (x-range)"),
        A("--fit", action="store_true", help="with ROW/COL and --box or --auto: the box made tight on the ink inside it (c009); with --from-reading, each box"),
        A("--from-reading", nargs="?", const="base", metavar="READING", help="R56: record the boxes a reading returned for its cells (default: the base) as their boxes"),
        A("--from-file", metavar="FILE", help="the boxes an agent worked out, however it did (JSON: [{\"row\", \"col\", \"box\": [x0,y0,x1,y1] permille | null, \"why\": if no box, \"how\": note}], or {\"ROW/COL\": box}; "
                                                    "an entry not of that form, or of a cell the element lacks, is named and refused, the others recorded); with --fit each box made tight on its ink"),
        A("--reviewed", metavar="NOTE", help="say you looked at this element's boxes on the page (dig-a view REF --cells) and what you found: placement is part of a unit's outcome"), by=True)
    cmd("pin-fit", cmd_pin_fit, "c009: box the figures with no box of their own (no word, only OCR noise) on their ink, over the stored pins, no re-pin",
        A("source", nargs="?", help="BOOK, or BOOK/pN[/ELEMENT]"), A("--write", action="store_true", help="store it in the sidecars"),
        A("--paddle", action="store_true", help="read the close-ups with Paddle too (GPU, one start a page); default RapidOCR alone"),
        A("--list", action="store_true", help="each table with figures to box"))
    cmd("pin-widen", cmd_pin_widen, "PIN_CODE 6: figures in digit groups ('1 130') boxed over all their groups, or said short, over the stored pins, no re-pin",
        A("source", nargs="?", help="BOOK, or BOOK/pN[/ELEMENT]"), A("--write", action="store_true", help="store it in the sidecars (code 6)"),
        A("--list", action="store_true", help="each table that changes"))
    cmd("pin-order", cmd_pin_order, "retired: the order rules are a per-book option (source.json pin_order); see docs/pin-fit.md",
        A("source", nargs="?", help="BOOK, or BOOK/pN[/ELEMENT]"), A("--write", action="store_true", help="store it in the sidecars (code 5)"),
        A("--list", action="store_true", help="each table that changes"))
    cmd("pin-noise", cmd_pin_noise, "R49: an OCR word that cannot be the printed figure becomes ocr_noise, not a disagreement: per book, over the stored pins",
        A("source", nargs="?"), A("--write", action="store_true", help="store the result in the sidecars"))
    cmd("explain-sums", cmd_explain_sums, "R50: try to explain each open sum doubt (look-alike digit, dropped digit, line twice or missing, carried gap) and say what was tried",
        A("source", nargs="?"), A("--write", action="store_true", help="record each attempt on its doubt"),
        A("--list", action="store_true", help="each doubt and what was found"), by=True)
    cmd("repin", cmd_repin, "pages of done units with no layout, word boxes or pin, and pins made by older code: list them, or --run to bring them up to date",
        A("source", nargs="?"), A("--run", action="store_true"), A("--limit", type=int), A("--batch", type=int, default=12, help="pages per layout and OCR batch"), by=True)
    cmd("skim", cmd_skim, "glance at pages: kind, printed page number, heading", SRC, A("first", type=int), A("last", type=int, nargs="?"),
        A("--step", type=int, default=1), A("--fresh", action="store_true", help="look again at pages already skimmed"))
    cmd("page", cmd_page, "find the pdf page that carries a printed page number", SRC, A("printed"))
    cmd("map-from", cmd_map_from, "map the entries of contents (or register) pages that have been read", A("ref", nargs="+", metavar="REF"),
        A("--title", help="column holding the entry (default: the column named 'title', else the first); id, name or position, alternatives with | (label|nr|2), ? = optional"),
        A("--page", help="column holding the printed page (default: the column named 'page', else the last)"),
        A("--label", help="column holding a table number (default: the column named 'label', if any)"), A("--kind", default="section"),
        A("--again", action="store_true", help="map again the lines whose entries were dropped (map-set --drop), as new entries"), by=True)
    cmd("map-check", cmd_map_check, "cross-check contents or register pages against the map entries other sources made", A("ref", nargs="+", metavar="REF"),
        A("--title"), A("--page"), A("--label"))
    cmd("map-resolve", cmd_map_resolve, "find the pdf pages of mapped entries", SRC, A("--grep"), by=True)
    cmd("notes", cmd_notes, "what readers have learned about a book (given to later readers)", SRC, A("--add"), by=True)
    cmd("find", cmd_find, "search a source (regular expression)", SRC, A("pattern"), A("--whole", action="store_true", help="first read with the local OCR the pages nobody could search (once; kept), so the whole book is searched"), A("--workers", type=int), A("--pages", type=int, nargs="+"), A("--max", type=int, default=40))
    cmd("text", cmd_text, "the text of a page, read on first request", REF, READER, BOX, HINT, A("--adopt", metavar="REASON"), by=True)
    cmd("read", cmd_read, "read something on a page as a new element", REF, A("--as", dest="name", required=True), A("--kind", default="table", choices=["table", "text"]),
        A("--reader", default="vlm", help="textlayer, ocr, vlm, or one set up in readers.toml (dig-a readers)"), BOX, HINT, A("--hint-file"),
        A("--number-columns", action="store_true", help="name the columns label, c01, c02 …"),
        A("--labels-from", metavar="REF", help="tell the reader the printed lines of another element, e.g. the settled facing page"), A("--rotate", type=float, default=0, metavar="DEG", help="straighten a skewed scan before the model sees it (as dig-a view --rotate)"),
        A("--no-tables", action="store_true", help="with --blocks: do not read a table the reading sees and no part holds as a table of its own (one more model call each); it stays as rows of the text for you to extract"), A("--blocks", action="store_true", help="R56: read the page as blocks with roles (heading, paragraph, display, example …) and every figure as its own element, with boxes (vision model)"),
        A("--contents", action="store_true", help="R71: read a contents page, list of tables or index line by line: role, level, label, title, page (vision model)"), by=True)
    cmd("reread", cmd_reread, "read an element again and compare", REF, A("--reader", default="vlm", help="textlayer, ocr, vlm, or one set up in readers.toml (dig-a readers)"), HINT, BOX,
        A("--hint-file"), A("--labels-from", metavar="REF"), A("--number-columns", action="store_true"),
        A("--adopt", metavar="REASON", help="make the new reading the base at once"),
        A("--trial", action="store_true", help="a trial reading: keep and compare it, print and count the differences, raise no doubts (use it on settled content)"), A("--rotate", type=float, default=0, metavar="DEG", help="straighten a skewed scan before the model sees it (as dig-a view --rotate)"),
        A("--no-tables", action="store_true", help="with --blocks: do not read a table the reading sees and no part holds as a table of its own (one more model call each); it stays as rows of the text for you to extract"), A("--blocks", action="store_true", help="R56: read again as blocks and figures (REF a page or its text element); --adopt makes the new reading the base"),
        A("--contents", action="store_true", help="R71: read a contents or index element again line by line with roles and levels; --adopt makes it the base"),
        A("--bands", type=int, metavar="N", help="R115: read the region in strips of N printed lines with the same reader and stitch them into one reading (a table whose lines slipped; docs/readers.md)"),
        A("--overlap", type=int, default=2, metavar="K", help="with --bands: lines each strip shares with the next (default 2)"), A("--answers", metavar="iNNN[,iNNN]", help="R115: the diagnoses this replacement answers (check:slip doubts, or yours: dig-a slips --diagnose)"), by=True)
    cmd("slips", cmd_slips, "R115: runs of figures a reading put a line or more off their labels, with what shows it; record a diagnosis; move the reader's figures back",
        REF, A("--reading", metavar="RID", help="look in this kept reading instead of the table as it stands (before adopting it)"),
        A("--all", action="store_true", help="also the runs too weakly shown to be raised as doubts"),
        A("--json", action="store_true"),
        A("--diagnose", action="store_true", help="record your diagnosis as a doubt with fields dig-a checks, before acting on it: --kind, "
          "--rows, --cols, --shift, and what showed it (--from-issue, --crop, --sum, --from-reading; one at least)"),
        A("--kind", choices=list(slips.KINDS), default="shift", help="with --diagnose: what is wrong (dig-a diagnose --help); shift: the lines' figures sit --shift lines off "
          "(shift), printed lines the reader made one (merged), figures the reader left out (lost)"),
        A("--rows", metavar="rA..rB", help="with --diagnose: the lines"),
        A("--cols", metavar="C[,C]", help="with --diagnose: the columns"),
        A("--shift", type=int, metavar="K", help="with --diagnose: the figures of these lines are printed K lines lower (+) or higher (-)"),
        A("--from-issue", metavar="iNNN", help="with --diagnose: the check:slip doubt that shows it (checked: same lines, columns, way)"),
        A("--crop", metavar="\"DPI: rNNN/col=FIG …\"", help="with --diagnose or --move: what a crop showed, the figures printed on those lines named "
          "(checked: they are where the shift puts the reader's figures)"),
        A("--sum", metavar="RELATION", help="with --diagnose or --move: a sum over cells (as --relation) that closes only with the figures moved (checked)"),
        A("--from-reading", metavar="RID", help="with --diagnose: another kept reading that has the figures where the shift puts them (checked)"),
        A("--seen", help="with --diagnose: what the print shows on these lines, short (e.g. 'r023 prints 22, the reading has 13')"),
        A("--move", metavar="ISSUE", help="move the reader's figures back as the slip doubt ISSUE says (no figure typed), after a look at the print: "
          "--crop naming a figure on a line of the run, or --sum; closes it"), by=True)
    cmd("diagnose", cmd_diagnose, "R115: record what you judge wrong in a reading as fields dig-a checks, before acting on it: "
        + "; ".join(f"{k}: {v[0]}" for k, v in slips.KINDS.items()), REF,
        A("--kind", choices=list(slips.KINDS), required=True),
        A("--rows", metavar="rA..rB", help="the lines (for missing lines: the lines beside them)"),
        A("--cols", metavar="C[,C]", help="the columns (a lost column: its printed name)"),
        A("--shift", type=int, metavar="K", help="a shift: printed K lines lower (+) or higher (-) than the reading has them"),
        A("--from-issue", metavar="iNNN", help="a doubt with fields that shows it (a check's, a disagreement, one with --relation/--crop/…)"),
        A("--crop", metavar="\"DPI: rNNN/col=FIG …\"", help="what you saw printed in named cells (checked against the table and the kind)"),
        A("--sum", metavar="RELATION", help="a sum over cells (as --relation): closes with the figures seen or moved and not as stored; else fails as stored"),
        A("--from-reading", metavar="RID", help="another kept reading that shows it (checked: its lines, columns or cells differ as the kind says)"),
        A("--seen", help="what the print shows, short"), by=True)
    cmd("block", cmd_block, "say of a block of a page's text which part it is (--part t05) and which group it stands in (--in \"left column\")", REF,
        A("--part", metavar="PART[/ROWS]", help="the part of this page the block is (t05, head), or the lines of it printed here (footnotes/r001, head/r002-r004); '-' none"),
        A("--in", dest="into", metavar="GROUPS", help="the groups it is inside, outermost first, joined by '>' ('-' none): your words for how the page is built"),
        A("--through", metavar="ROW", help="every block from REF's through this one"), A("--reason"),
        A("--add", action="store_true", help="add a block the reading did not give (REF: the text element; with --after bNNN, else first)"),
        A("--after", metavar="ROW"), A("--as", dest="role", metavar="ROLE", help="with --add: the block's role (footnote, heading, paragraph …)"),
        A("--text", help="with --add: what the page prints there, when no part holds it"),
        A("--box", nargs=4, type=float, metavar=("X0", "Y0", "X1", "Y1"), help="where the block is printed (permille of the page), recorded as "
          "its hand box (as dig-a pin TEXT/bNNN/text --box). A block added in the wrong place is taken out with dig-a drop TEXT/aNNN "
          "--seen … --reason … and added again"), by=True)
    cmd("witness", cmd_witness, "lay the page's other machine readings (each OCR engine, the PDF's text layer) beside a part or a page: where "
        "they read a figure otherwise. Prints; stores and refuses nothing", REF, A("--all", action="store_true", help="every difference, not the first 40"))
    cmd("blank", cmd_blank, "say that a page prints nothing (checked against its OCR words and the parts on it, or refused); hand-in then "
        "takes it as complete with no element. Without --seen: the statements recorded", REF,
        A("--seen", help="what the page shows: an empty leaf, show-through of the other side, a stain"),
        A("--withdraw", metavar="WHY", help="take the statement back: the page is not blank after all"), by=True)
    cmd("looked", cmd_looked, "answer an item of the unit's list that asks a question: you looked and the page is right as it stands "
        "(the item is left off while the fact is the same); without --item: the answers recorded", REF,
        A("--item", metavar="KEY", help="the item's key, as its fix line gives it"), A("--seen", help="what is printed there"),
        A("--because", help="why it stays as it is"), A("--withdraw", action="store_true", help="take the answer back: the item is asked again"),
        A("--held-by", action="append", metavar="PART/ROW[/COL]", help="a printed line no part holds: a unit that holds it, one per flag, repeated (checked: together they must spell it)"),
        A("--not-print", metavar="WHAT", help="a printed line no part holds that is no print at all (show-through, a stain, an OCR invention)"), by=True)
    cmd("see", cmd_see, "ask the vision model any question about a page or a region (--box); prints the answer, stores nothing", REF,
        A("--ask", required=True, help="the question, in your words"), BOX, READER)
    cmd("contents", cmd_contents, "R71: contents pages and indexes: a book's (SLUG), or one element's lines with role and level, the pdf page and "
        "element each page number names, and the link check; REF/ROW --as ROLE [--level LEVEL] records what a line is",
        A("ref", metavar="SLUG[/pN[/EL[/ROW]]]"), A("--as", dest="role", choices=list(contents.ROLES) + ["-"]),
        A("--level", choices=list(contents.LEVELS)), A("--reason"), A("--open", action="store_true", help="only entries with a page number not linked to its element"),
        A("--json", action="store_true"), by=True)
    cmd("figures", cmd_figures, "R56: the figures of a book or page (number, caption, box, what it shows, lettering); on one figure set --shows/--number/--caption",
        A("ref", metavar="SLUG[/pN[/figNN]]"), A("--shows"), A("--number"), A("--caption"), by=True)
    cmd("refs", cmd_refs, "R56, R69: printed references (footnote marks, 'see notes at end of table', '(continued)', 'see Table 12', Eq. (3), "
        "Fig. 41, a key) of a book, page, unit or element with their targets; --add records one by hand",
        A("ref", metavar="SLUG[/pN[/EL[/ROW[/COL]]]]"), A("--unit", help="the pages of this unit (and the elements it made outside them)"),
        A("--open", action="store_true", help="only the references with no target"), A("--list", action="store_true", help="with a book: every reference"),
        A("--unexplained", action="store_true", help="with a book (or a page): the marks and ways of printing figures that nothing explains, one line each; then the printed notes (keyed by a number or a symbol) that no mark leads to"),
        A("--add", action="store_true", help="record a reference printed at REF (an element, a line, a cell)"),
        A("--kind", help="note, continuation, table, figure, equation, article, page, section, key, other"),
        A("--printed", help="the words printed ('See notes at end of table', 'see Table 12', '(continued)')"),
        A("--mark", help="kind note: the mark it is for (all the element's marks when not given)"),
        A("--key", help="the number or name it points at ('12' in 'see Table 12')"),
        A("--to", metavar="pN/ELEMENT[/ROW]", help="the target, an element of the book (extracted, or to extract: this unit may make it)"),
        A("--place", metavar="pN", help="the target is printed there and not extracted (a link is enough: say why with --why)"),
        A("--box", type=float, nargs=4, metavar=("X0", "Y0", "X1", "Y1"), help="with --place: where on that page (permille)"),
        A("--external", metavar="TEXT", help="a work outside the book (recorded, never chased)"),
        A("--none", metavar="WHY", help="no target: not-printed (the book prints no note for it), not-a-mark (an exponent, a unit), not-found"),
        A("--looked", help="with --none: what you looked at"), A("--why", help="one line: why extracted, only linked, or none"),
        A("--withdraw", metavar="xN", help="take back a recorded reference (--why)"), by=True)
    cmd("import", cmd_import, "keep a CSV made elsewhere as a reading", REF, A("csv"), A("--method", required=True, help="how it was made"),
        A("--kind", default="table", choices=["table", "text"]),
        A("--lines", action="store_true", help="the file is compact lines, not CSV: `label | v v v // note`, `_` blank, `# heading`"),
        A("--columns", help="with --lines: the column names, comma separated, label column first"),
        A("--adopt", metavar="REASON", help="on an element that has a base: make the file the base at once (R115: its differing cells are doubted as with import then adopt, and --answers names what it answers)"),
        A("--brackets", choices=["key", "value"], help="with --lines: `95[(39)]` is a footnote key set aside (key) or the cell as printed, a bracketed count "
          "(value); default: source.json \"brackets\", else key"),
        A("--markup", action="store_true", help="R53: cells typed with markup (*italic*, [x]{.smallcaps}, ^1)^) keep it as their printed formatting"),
        A("--answers", metavar="iNNN[,iNNN]", help="R115: with --adopt over an existing reading, the diagnoses it answers"),
        A("--no-reader", metavar="WHY", help="R111: why no reader can read this table's figures (handwriting, a drawing, a layout every reader "
          "fails on after rereading on crops was tried): figures no reader read are refused without it"),
        A("--from", dest="from_ref", action="append", metavar="pN/PART", help="R111: a part on another page whose reading this table is "
          "taken from (a spread, a column read whole); its readings count as the readers' figures, as the page's own parts do"), by=True)
    cmd("typed", cmd_typed, "R111: the typed figures of an element (or a book's) that differ from every vision model reading, and what the "
        "record says of each; --crossread puts the readers on a crop of each first (agree: a note of what they read, no check against the print; else a doubt for your eye)",
        A("ref", metavar="SLUG[/pN[/ELEMENT]]"), A("--crossread", action="store_true", help="read each unanswered one on its crop (R108) and record the result"),
        A("--flag", action="store_true", help="raise a doubt check:typed on each unanswered one at once, without asking the readers first"),
        A("--all", action="store_true", help="list every such cell, answered ones too"), READER, by=True)
    cmd("compare", cmd_compare, "compare a kept reading with the current content, raising a doubt where they differ", REF, A("reading"),
        A("--figures", action="store_true", help="compare rows of figures in order, ignoring labels"), by=True)
    cmd("readings", cmd_readings, "all readings of an element side by side, for a run of rows", REF, A("--rows", metavar="FIRST:LAST"))
    cmd("recompare", cmd_recompare, "compare all kept readings with the content again (after adopting another base), then vote", REF, by=True)
    cmd("vote", cmd_vote, "settle disagreements between three or more readings by majority", REF, by=True)
    cmd("batch", cmd_batch, "read a run of pages unattended: readings, comparison, vote", SRC, A("first", type=int), A("last", type=int),
        A("--as", dest="name", required=True), A("--reader", default="vlm"), HINT, A("--hint-file"),
        A("--readings", type=int, default=2), A("--extra", type=int, default=2, help="how many more readings a page may get when the first ones disagree"),
        A("--hint-even", help="added to the hint on even pdf pages (often a book's left-hand pages)"), A("--hint-odd", help="added on odd pdf pages"),
        A("--number-columns", action="store_true", help="name the columns label, c01, c02 … whatever the reader called them"),
        A("--labels-from-facing", action="store_true", help="on odd pages, give the reader the lines of the even page before (settle it first)"),
        A("--parallel", type=int, default=4), by=True)
    cmd("adopt", cmd_adopt, "make another reading the base", REF, A("reading"), A("--reason", required=True),
        A("--carry", action="store_true", help="carry earlier corrections onto it (default for machine readings)"),
        A("--fresh", action="store_true", help="do not carry earlier corrections (default for a typed/imported table)"),
        A("--no-tables", action="store_true", help="a blocks reading: do not read the tables it sees and no part holds as tables of their own"), A("--answers", metavar="iNNN[,iNNN]", help="R115: the diagnoses this replacement answers (check:slip doubts, or yours: dig-a slips --diagnose)"), by=True)
    cmd("show", cmd_show, "an element's content (ref@N for an earlier version)", REF, A("--csv", action="store_true"),
        A("--lines", action="store_true", help="in the import --lines format, to edit and import back"),
        A("--no-keys", action="store_true", help="hide the footnote keys the reading set aside"),
        A("--wide", action="store_true", help="do not cut labels and cells at 28 characters"),
        A("--reading", metavar="ID", help="one kept reading as it was read (a blocks reading: each block's role and the part it is), "
                                          "to compare readings before adopting one"))
    cmd("view", cmd_view, "an image of a page, element, row or cell; of several cells, one contact sheet",
        A("ref", nargs="*", help="a page, element, row or cell; several cells (REF/ROW/COL, then rNNN/COL of the same element) give one "
          "contact sheet, each crop labelled with its cell, stored value and OCR word"),
        A("--list", metavar="FILE", help="the cells of a contact sheet, one a line"),
        A("--cols", type=int, default=2, help="contact sheet: crops a row"), BOX, A("--dpi", type=int), A("--pad", type=float, default=0),
        A("--rotate", type=float, default=0, metavar="DEG", help="rotate the image to straighten a skewed scan (e.g. -1.2)"),
        A("--grid", action="store_true", help="draw permille marks (red: down, blue: across) to place boxes"),
        A("--layout", action="store_true", help="draw the page's stored layout regions (dig-a layout), numbered"),
        A("--cells", action="store_true", help="draw an element's pinned cell boxes by status, and the printed lines no cell holds (dig-a pin)"),
        A("--ys", action="store_true", help="print as text where each printed line (or each row of an element) is, in permille, to pick a box without the image"),
        A("--plain", action="store_true", help="a cell's crop without the frame round the cell's own box"))
    cmd("crossread", cmd_crossread, "R108: ask the readers about cells, as text: each cell described by the vision model and read by "
        "the local OCR, compared with the stored value and the table's sums; says which cells still need your look",
        A("ref", nargs="*", help="cells (REF/ROW/COL, then rNNN/COL of the same element), a row (REF/ROW: its figures), or an element with --open"),
        A("--list", metavar="FILE", help="cells, one a line"),
        A("--open", action="store_true", help="an element's held cells (?) and the cells of its open doubts"), BOX,
        A("--reader", default="vlm", help="the vision model: vlm (the default provider) or vlm:PROVIDER[:MODEL]"),
        A("--no-ocr", action="store_true", help="leave out the local OCR"), A("--no-vlm", action="store_true", help="leave out the vision model"),
        A("--parallel", type=int, default=8, help="vision-model calls at a time (the provider's own limit still holds)"),
        A("--max", type=int, default=80, help="refuse more cells than this"), A("--json", action="store_true"))
    cmd("sheet", cmd_sheet, "many pages at a glance, as one image", SRC, A("first", type=int), A("last", type=int), A("--step", type=int, default=1),
        A("--cols", type=int, default=6), A("--dpi", type=int, default=40))
    cmd("quality", cmd_quality, "how much of each element's first reading had to be repaired", SRC, A("--element", help="only elements with this name"),
        A("--first-by", metavar="TEXT", help="only elements whose first reading was made by someone whose name contains TEXT"))
    cmd("diff", cmd_diff, "compare an element with the same element in another library (a trial copy)", REF, A("--other", required=True, metavar="LIBRARY"),
        A("--max", type=int, default=20))
    cmd("coverage", cmd_coverage, "the printed lines no part holds where they are printed", REF, A("--figures", action="store_true", help="also the figure words (dig-a ocr) that no settled cell claims"),
        A("--without", action="append", metavar="PART", help="as if these parts (names, comma-separated) were not there: what retiring them would leave unheld"),
        A("--json", action="store_true", help="every printed line with what holds it"),
        A("--text-only", action="store_true", help="also list the lines held only by the text of a unit whose place is unknown"))
    cmd("trace", cmd_trace, "where a value came from and what happened to it", REF, A("--json", action="store_true"))
    CITES = A("--cites", action="append", metavar="TARGET", help="R52: what this rests on (repeatable): fn:1, fn:p47/footnotes/r006, head:\"Tot. (1)\", head:COLUMN, r019/col, p49/t8b/r020")
    WAITS = A("--waits-on", action="append", metavar="PLACE[:what]", help="R110: print elsewhere in the book, not read yet, that would settle "
              "this doubt (repeatable): pN, pN/ELEMENT[/ROW[/COL]] or SLUG/pN, then ':what it shows'. When it is read, the doubt goes back on "
              "its unit's refresh list. A place already read is refused: settle with it (--settled-by same:…) or cite it")
    FACT = [A("--relation", action="append", metavar="EQUATION", help="R114: an equation over cells dig-a checks against the stored cells "
                "(every reading of their held digits tried), repeatable: \"r016 + r017 + r018 = r025/total_lota_o - r015 - r019..r024\"; terms rNNN (this "
                "column), rNNN/col, pN/part/rNNN/col, ranges rA..rB, a digit rNNN[-1] (last) or rNNN[0] (first), numbers as the book prints "
                "them, a factor 32*r005. A sum that is off is a relation too: \"r001..r010 - r011 = 10\""),
            A("--same", action="append", metavar="CELL", help="R114: the same figure printed in another cell (checked: it holds it)"),
            A("--crop", action="append", metavar="DPI:WHAT", help="R114: what a crop showed, and at what dpi: \"700:[2]=9 the hundreds digit has the pinch of a 9\" (a digit counts as seen only when named, [place]=digit, place from 0 or -1 for the last)"),
            A("--read", action="append", metavar="READER=VALUE", help="R114: what a reader read here: vlm=59.067, ocr=59.667"),
            A("--candidates", metavar="A|B", help="R114: the readings the print leaves (look-alike digits): \"139.381|130.381\""),
            A("--fact-file", metavar="FILE", help="R114: the same fields as JSON: {\"relation\": [...], \"same\": [...], \"crop\": [{\"dpi\": 700, "
                "\"saw\": \"...\"}], \"read\": {\"vlm\": \"...\"}, \"candidates\": [...], \"text\": \"...\"}")]
    cmd("flag", cmd_flag, "raise a doubt about a cell, row or element", REF, A("--reason", required=True, help=f"at most {facts.MAX_TEXT} characters; the rest in the fields"),
        A("--found-by", default="reader"), WHY, EVID, CITES, WAITS, *FACT, by=True)
    cmd("name", cmd_name, "R46: an element's name for a reader: REF --printed \"Table 57C · title\" or --ours \"…\"; BOOK --missing, --coverage, --backfill",
        A("ref", nargs="?", help="an element (slug/pN/name), or a book"), A("--printed", help="the table number and title as printed (shorten the title, keep the number); at most "
                                                                                       f"{names.MAX} characters"),
        A("--ours", help=f"a short description in your words, when the print gives no name; at most {names.MAX} characters"), A("--missing", action="store_true"),
        A("--coverage", action="store_true"), A("--backfill", action="store_true"), A("--dry-run", action="store_true"), by=True)
    cmd("reasons", cmd_reasons, "R45 reason codes: the list; REF --issue iNNN --why/--evidence records a doubt's codes; --other, --coverage, --backfill",
        A("ref", nargs="?", help="a book (for --other/--coverage/--backfill) or an element"), A("--issue"), WHY, EVID, A("--text", help="what 'other' means here"), CITES,
        A("--other", action="store_true", help="doubts coded 'other', grouped: recurring ones become codes in a project step"),
        A("--coverage", action="store_true", help="coded share per book and kind (doubt, held, misprint)"),
        A("--backfill", action="store_true", help="code the doubts written before the codes, by deterministic rules (only where a rule is sure)"),
        A("--dry-run", action="store_true"), by=True)
    cmd("check", cmd_check, "let a table check its own arithmetic",
        A("ref", help="one element, SLUG/pN/ELEMENT (no --page: several pages' open doubts are `dig-a issues SLUG --page N`)"),
        A("--dry-run", action="store_true", help="show what it finds without raising or settling any doubt"), by=True)
    cmd("fix", cmd_fix, "correct a cell after looking at the page", REF, A("--to", required=True), A("--seen", required=True, help="what is literally printed there"),
        A("--reason", required=True, help=f"at most {facts.MAX_TEXT} characters; the rest in the fields"), A("--expect", help="refuse unless the cell currently holds this"), BOX, *FACT, by=True)
    cmd("hold", cmd_hold, "hold an illegible figure in one call: fix to the form with ?, keep a doubt open, say what to use meanwhile", REF,
        A("--to", help='the held form: the figure as printed with one ? for each character the print does not show, e.g. "7?6", "1.??9$200" '
          '(a claim that settles it checks the visible characters against its value); omit it (or give the form the cell has) when the cell already holds a "?"'), A("--seen", required=True), A("--use", required=True, help="the value to use meanwhile"),
        A("--decision", help=f"a few words (at most {facts.MAX_TEXT} characters) for what the fields do not hold"), A("--reason"), A("--expect"), BOX, WHY, EVID, CITES, WAITS, *FACT, by=True)
    cmd("amend", cmd_amend, "correct many cells from an edited CSV of the content, after one look at the page", REF, A("csv"),
        A("--seen", required=True), A("--reason", required=True), BOX, A("--answers", metavar="iNNN[,iNNN]", help="R115: the diagnoses this replacement answers (check:slip doubts, or yours: dig-a slips --diagnose)"), by=True)
    cmd("confirm", cmd_confirm, "settle a doubt: the value stands (on a cell with no doubt, --outcome 'as printed' --no-doubt records that it was "
        "checked against the print)", REF, A("--seen", required=True), A("--note", help=f"at most {facts.MAX_TEXT} characters; the rest in the fields"), A("--issue", help="one issue by id"), A("--no-doubt", action="store_true", help="the cell has no doubt: record that it was checked against the print and stands"), A("--rows", metavar="FIRST:LAST", help="all doubts on these rows"),
        A("--outcome", default="as printed", choices=["as printed", "not an error", "misprint kept"]), WHY, EVID, CITES, *FACT,
        A("--resettle", action="store_true", help="R52: settle a closed doubt (--issue) again with a new outcome; --note says why the understanding changed"), by=True)
    cmd("decide", cmd_decide, "record what to use meanwhile for an open doubt, and why (the doubt stays open for a person)", REF,
        A("--decision", help=f"a few words (at most {facts.MAX_TEXT} characters) for what the fields do not hold; left out, dig-a says the fields"),
        A("--use", help="the value to use meanwhile, if not the recorded one"), A("--issue"), WHY, EVID, CITES, WAITS, *FACT,
        A("--settled-by", action="append", metavar="CLAIM", dest="settled_by",
          help="R82: other print leaves this one reading, as a claim dig-a checks: sum:TOTAL=PART+PART+… (cells, one of them this one) or "
               "same:CELL (the same printed whole elsewhere) or same:CELL/SCALE@SOURCE (the same figure printed elsewhere at another scale, e.g. "
               "whole in units where this table is in thousands: same:p69/poultry/r004/1936/1000@head:Thousand head; SOURCE, a head or cell, "
               "states the scale) or rate:CELL=BASE*RATE@SOURCE (a figure computed from another by a printed rate, "
               "e.g. a duty at 7%%; SOURCE the cell or head:TEXT that prints the rate; a reading fits when CELL is BASE x RATE truncated or "
               "rounded to CELL's last printed place, BASE exact when printed to the book's smallest unit (réis); the book's numbers "
               "by_rate, measured with dig-a numbers BOOK --rates, says which; a restored BASE counts by its value to use; refused unless "
               "exactly one reading fits) "
               "or ratio:CELL=A÷B*SCALE@SOURCE (a figure printed as the quotient of two printed figures, a yield or eggs per hen; CELL, A "
               "or B the doubted cell; SOURCE the head over CELL that says what it is, and the heads that state the scale, joined by &). "
               "A scaled same: and ratio: count every printed figure as half a unit of its last place either way and try every reading of "
               "the doubted cell, rounded or truncated: refused unless exactly one fits. "
               "Checked, the doubt is not a question for a person; refused when it does not hold. A cell with no open doubt of its own "
               "gets one, raised by this decision (no dig-a flag first; --why and --evidence required)"),
        A("--with", action="append", metavar="CELL=VALUE", dest="with_",
          help="another held cell of the sum: claim restored together with this one, and its value to use (rNNN/col=VALUE or "
               "pN/part/rNNN/col=VALUE; repeat for each). Every reading of the hidden digits of these cells is tried: accepted only when "
               "exactly one closes the sum and it is the values given; each cell's open doubt is decided with the same claim"), by=True)
    cmd("complaints", cmd_complaints, "agents' harness complaints, filed and counted until fixed or rejected", SRC,
        A("--unfiled", action="store_true", help="harness lines of reports not yet filed"),
        A("--file", metavar="UNIT", help="file a report's complaint: with --text (new) or --same cNNN (seen again); with neither: nothing to file"),
        A("--text"), A("--same", metavar="cNNN"), A("--scope-new", choices=["book", "dig-a", "diga", "folio"], dest="scope_new"),
        A("--recurs", metavar="SLUG:cNNN,…", help="with --text: the complaints (any book) marked fixed whose cause this is again; without it, found by their words"),
        A("--fixed", metavar="cNNN"), A("--rejected", metavar="cNNN"), A("--reopen", metavar="cNNN"), A("--how"),
        A("--awaiting-refresh", metavar="cNNN", help="fix ready, awaiting refresh: the cause is fixed in dig-a, the legacy pages still need "
          "`harness refresh`; stays open, closed when every unit on its comment's pages is refreshed"),
        A("--scope", nargs=2, metavar=("cNNN", "book|diga")), A("--all", action="store_true"),
        A("--claim", metavar="cNNN", help="R57: a complaint that says dig-a lacks or cannot do something, checked: with --verified or --refuted"),
        A("--verified", metavar="HOW", help="--claim: it holds; how it was checked (code, docs, a command tried)"),
        A("--refuted", metavar="WHY", help="--claim: it does not hold, and why"), A("--in-part", action="store_true", help="--refuted: only in part"), by=True)
    cmd("benchmark", cmd_benchmark, "re-read a book's benchmark tables with its current method and score them", SRC,
        A("--history", action="store_true", help="only print earlier scores"), by=True)
    cmd("progress", cmd_progress, "is dig-a improving: per book and day (or wave) units, minutes and $ per unit, first-reading error, errors caught, doubts, coverage, benchmark, steps (R42)",
        A("source", nargs="?"), A("--since", metavar="YYYY-MM-DD"), A("--by", choices=["day", "wave"], default="day"),
        A("--steps", action="store_true", help="list each step under its bin with what it claimed"), A("--json", action="store_true"))
    cmd("reading-trial", cmd_reading_trial, "R43: try one reading change on the benchmark tables against the current method, kept only if better beyond the noise", SRC,
        A("--change", help="what is tried, in a few words"), A("--hint", metavar="FILE", help="this hint file instead of each table's own"),
        A("--prompt-note", help="a line added to each table's hint"), A("--box", metavar="pad:N|page", help="each table's box widened by N permille (negative narrows), or the whole page"),
        A("--model", help="another vision model for the trial reads"), A("--repeat", type=int, help="reads per arm (default: [benchmark] repeat, 2)"),
        A("--markup", action="store_true", help="R53: the trial reads ask for the printed formatting as markup (docs/markup.md); values are scored on the plain text"),
        A("--tables", nargs="+", metavar="pNNN/NAME", help="only these benchmark tables"), A("--ideas", action="store_true", help="list ideas for a change"), by=True)
    cmd("lessons", cmd_lessons, "what every book learned (brief lessons, experiment results), searchable",
        A("pattern", nargs="?"), A("--book"), A("--limit", type=int, default=25))
    cmd("blobs", cmd_blobs, "the sources' original files kept in the store (self-contained): status here, push to a store, pull back by hash",
        A("action", choices=["status", "push", "pull"]), A("store", nargs="?", help="an rclone remote (nc-csic:agents/dig-a-online, r2:BUCKET) or a folder"))
    cmd("pictures", cmd_pictures, "R62: the book's pictures (drawn forms, seals, symbols in text or cells), each with an id: list, --check, --register-cells",
        SRC, A("--page", nargs="+", help="pdf pages"), A("--check", action="store_true", help="a ▣ with no id, an id whose place is lost or used twice"),
        A("--hashes", action="store_true", help="with --check: also re-cut each crop and compare its hash"),
        A("--register-cells", action="store_true", help="give ids to cells that are only ▣ and have a box (a forms table's drawn forms)"), by=True)
    cmd("over", cmd_over, "measure over the whole library in parallel: SCRIPT defines each(el, st) -> anything JSON holds, or None; results to "
        "SCRIPT.results.jsonl, numbers summed per book (reads only)", A("script"), A("--books", help="only these books, comma separated"),
        A("--kind", default="table", choices=["table", "text", "all"]), A("--workers", type=int), A("--out", metavar="FILE"))
    cmd("judge", cmd_judge, "R60: an independent agent (Opus) judges a proposed change: useful overall, a book's matter, a page's matter, or ad hoc",
        A("paths", nargs="*", help="what changed (git diff HEAD of these paths, new files included); default everything"),
        A("--why", help="why the proposer says it is needed"), A("--book", help="the change is for this book (its method, hints, brief, checks)"),
        A("--change", metavar="FILE", help="a description of the change instead of a diff"),
        A("--dry-run", action="store_true", help="print the command and the prompt, launch nothing"))
    cmd("project", cmd_project, "the project harness: feedback from every book improves dig-a itself",
        A("action", choices=["status", "feedback", "improve", "run"]), A("--what"), A("--result"), A("--unchanged-because"),
        A("--task", metavar="FILE", help="run: a change to dig-a (a tool run, on Opus) instead of the project step"),
        A("--note", metavar="FILE", help="run: context for the agent, added to its prompt"),
        A("--dry-run", action="store_true", help="run: print the command and the prompt, launch nothing"),
        A("--refresh-item", metavar="KIND[,KIND]", help="improve: the refresh item(s) (src/diga/refresh.py) through which accepted units catch up with this change"),
        A("--no-refresh-because", help="improve: why accepted units need no refresh for this change"),
        A("--judged", metavar="RUN", help="improve: the judge run that found this step's change useful (dig-a judge, R60)"),
        A("--not-judged-because", help="improve: why no judge was needed (e.g. nothing kept)"),
        A("--expects", help="improve: the progress numbers this step should move, 'first_error_vlm:down, min_per_unit:down' (dig-a progress)"),
        A("--add", metavar="TEXT", help="feedback: add an item to the next project step's ranked list (marked 'from the coordinator')"),
        A("--limit", type=int, default=25, help="feedback: how many ranked items to print"), A("--json", action="store_true"), by=True)
    sp = sub.add_parser("cost", help="cost of the work: tokens, wall time, vlm calls, GPU time, API dollars, weekly-limit share (docs/cost.md)",
                        add_help=False)
    sp.add_argument("rest", nargs=argparse.REMAINDER)
    sp.set_defaults(fn=lambda a: __import__("diga.cost", fromlist=["main"]).main(a.rest))
    cmd("harness", cmd_harness, "run a book harness: hand out units, accept them on checks, force an improvement step between waves", A("action", choices=["init", "status", "next", "brief", "done", "release", "improve", "recheck", "refresh-list", "refresh", "run", "runs"]),
        SRC, A("unit", nargs="?"),
        A("--wave", action="store_true", help="run: the next units of the wave, one agent each, in parallel"),
        A("--n", type=int, help="run --wave: this many units (default: [book] wave less the units done since the last step)"),
        A("--step", action="store_true", help="run: the book's improvement step"),
        A("--until-settled", action="store_true", help="run: units (--units N, default none), then rounds of triage and runs until nothing is left that an agent could settle (R89)"),
        A("--units", type=int, help="run --until-settled: run this many more units first"), A("--rounds", type=int, default=3, help="run --until-settled: at most this many rounds (default 3)"),
        A("--no-catch-up", action="store_true", help="run --until-settled: do not first refresh the accepted units that are behind dig-a as it is now"),
        A("--note", metavar="FILE", help="run: the coordinator's context for the agent (purpose, what exists), added to its prompt"),
        A("--dry-run", action="store_true", help="run: print the command and the prompt, launch nothing, claim nothing; done: list what hand-in would refuse now, record nothing (the book's own [done] check commands still run)"),
        A("--take-over", action="store_true", help="run: start a run on a unit claimed by a session that holds no run"),
        A("--refresh", action="store_true", help="R51: brief/done/release of a refresh of an accepted unit (harness refresh claims one)"),
        A("--json", action="store_true", help="refresh-list: the checklists as JSON"),
        A("--limit", type=int, help="refresh-list: at most this many units"), A("--report"), A("--what"), A("--result"), A("--harness-unchanged-because"),
        A("--refresh-item", metavar="KIND[,KIND]", help="improve: the refresh item(s) (src/diga/refresh.py) through which accepted units catch up with this change"),
        A("--no-refresh-because", help="improve: why accepted units need no refresh for this change"),
        A("--reading-trial", help="improve: the reading change tried on a fresh page, and what it measured"),
        A("--no-reading-trial-because", help="improve: why no reading change was tried this step"),
        A("--all", action="store_true", help="refresh-list: also units with nothing to refresh; with a UNIT: every cell of each item, not the first few"),
        A("--judged", metavar="RUN", help="improve: the judge run that found this step's change useful (dig-a judge, R60)"),
        A("--not-judged-because", help="improve: why no judge was needed (e.g. nothing kept)"),
        A("--expects", help="improve: the progress numbers this step should move, e.g. 'min_per_unit:down' (dig-a progress)"),
        A("--trial", action="store_true", help="run: a try of the system on a few pages (--pages): the brief and [done] checks on those pages, no unit marked done"),
        A("--comments", action="store_true", help="run: one agent on every reviewer comment queued for the book (R63; `dig-a comments --work` starts these)"), A("--pages", help="run --trial: one to four pdf pages, e.g. 1106-1107"),
        A("--full", action="store_true", help="recheck: run every unit, also those unchanged since they passed"), by=True)
    cmd("left-out", cmd_left_out, "record that lines on some pages are left out of every element on purpose (method/left-out.toml, locked like record)", SRC,
        A("pages", help="pdf pages: 362, 362,363 or 350-353"), A("--why", required=True, help="what the lines are and where they are held, or why they are not content"), by=True)
    cmd("record", cmd_record, "append TOML to a book's method file safely (locked, validated)", SRC, A("file", help="e.g. method/experiments.toml"),
        A("--text"), A("--text-file"))
    cmd("review", cmd_review, "a local page showing open doubts with their crops, for a person to settle", A("source", nargs="?"),
        A("--port", type=int, default=8765), A("--out", help="write a static snapshot instead of serving"),
        A("--all", action="store_true", help="also doubts with no working decision yet (still being worked)"), by=True)
    cmd("viewer", cmd_viewer, "a local web viewer: the scan beside what dig-a extracted from it, for every book (read only)",
        A("--port", type=int, default=8770), A("--host", default="127.0.0.1", help="address to listen on (default: this computer only)"),
        A("--agents", action="store_true", help="also run the comments worker (as `dig-a comments --work`): comments sent to agents start runs (R63)"))
    cmd("publish", cmd_publish, "the viewer online (docs/online.md): a static site with its function in OUT/site, page images and comments for a Nextcloud folder in OUT/cloud; incremental",
        A("out"), A("--books", nargs="+", metavar="SLUG[:PAGES]", help="books to publish, each optionally with pdf pages (iia-1938-39:302-305,310); default: every book with something read"),
        A("--images", choices=["share", "proxy"], default="share", help="share: images from a public URL (--image-url: an R2 public bucket or a Nextcloud share link); proxy: through the function, behind the login"),
        A("--image-url", help="URL template of an image, with {path} (slug/p0012.jpg), or {dir} and {file}; e.g. https://cloud.example.org/public.php/dav/files/TOKEN/{path}"),
        A("--function", default="/fn", help="where the function answers (default /fn)"),
        A("--project", help="the Cloudflare Pages project's name, written into OUT/site/wrangler.toml"),
        A("--live", action="store_true", help="the whole of a publish in one go (R100): pull what reviewers wrote online into the books, publish, deploy the site, push images and comments to the store (needs --r2-bucket and wrangler logged in)"),
        A("--dry-run", action="store_true", help="--live: say what the store holds and what would be imported and uploaded; change nothing"),
        A("--r2-bucket", help="the R2 bucket that keeps the store (reviewer writes, comments, images), bound to the function as FOLIO_BUCKET"),
        A("--all-pages", action="store_true", help="also pages nothing has been read on (images and page data)"),
        A("--no-images", action="store_true", help="data only, no page images"), A("--force", action="store_true", help="write everything again"))
    cmd("reviews", cmd_reviews, "online reviewers' writes: pull them into the books (comments, answers, proposed fixes as doubts); user NAME makes a password hash; secret makes a session key",
        A("action", choices=["pull", "user", "secret"]), A("name", nargs="?", help="user: the user's name"), A("--password", help="user: this password instead of a random one"),
        A("--from", dest="source_dir", metavar="DIR", help="pull: a copy of the Nextcloud folder (its <slug>/reviews/*.json)"),
        A("--webdav", metavar="URL", help="pull: the folder's WebDAV URL (NC_USER and NC_APP_PASSWORD from the environment)"),
        A("--books", nargs="+", metavar="SLUG", help="pull: only these books"), A("--dry-run", action="store_true", help="pull: say what would be imported"), by=True)
    cmd("comments", cmd_comments, "comments a person left in the viewer, each with a brief for an agent; --answer ID --text to reply", A("source", nargs="?"),
        A("--queued", action="store_true", help="comments sent to an agent from the viewer with no answer since (every book, or the one named)"),
        A("--json", action="store_true", help="with --queued: as JSON (slug, id, sent, brief, ...)"),
        A("--page", type=int), A("--all", action="store_true", help="closed ones too"), A("--answer", metavar="ID", help="the comment to answer, e.g. c003"),
        A("--text", help="the answer"), A("--close", action="store_true", help="close it with the answer"),
        A("--cause", metavar="cNNN", help="the complaint filed for the error the comment found (found by itself when its text starts 'comment cNNN')"),
        A("--no-error", metavar="WHY", help="the comment reported no error on the page: why (a question, a tool remark, the print is as read)"),
        A("--uncaused", action="store_true", help="answered comments with no cause recorded (every book, or the one named), each with how to give it one"),
        A("--cause-of", metavar="ID", help="record the cause of an answered comment (with --cause cNNN or --no-error WHY), no new answer"),
        A("--reach", choices=["cell", "table", "book", "project"], help="how far the comment's cause reaches (R44); with --cause-of alone, records only the reach"),
        A("--elsewhere", type=int, metavar="N", help="with --reach book: on how many other pages of the book the same holds (R63)"),
        A("--send", metavar="ID", help="send a comment (again) to agents: the worker takes it; clears 'needs the coordinator' (R63)"),
        A("--work", action="store_true", help="the comments worker: every few seconds, a comments run for each book with comments sent to agents and no run going (R63)"),
        A("--every", type=float, metavar="S", help="--work: seconds between looks (default [comments] every_seconds, 5)"),
        A("--once", action="store_true", help="--work: one look, then stop"), by=True)
    cmd("identity", cmd_identity, "check identities a table states (total = a + b; r076 = r051 + r055; total >= m + vf), list where they fail", REF,
        A("exprs", nargs="+", metavar="EXPR", help='"totaal = runderen + buffels", "c20 = c01 + ... + c19", "r076 = r051 + r055", "tot >= m + vf", "avg = mean(jan ... dec)", "min <= avg <= max"'),
        A("--tol", help="allowed difference: 1 (absolute) or 0.5%% (of the larger side); default 0, printed figures are exact"),
        A("--rows", metavar="FIRST:LAST", help="only these lines"), A("--cols", metavar="FIRST:LAST", help="group lines: only these columns"),
        A("--flag", action="store_true", help="raise a doubt on each failing cell (found_by identity:EXPR); a rerun settles those that hold now"), by=True)
    cmd("retire", cmd_retire, "take an element out of use (kept, never deleted)", REF, A("--reason", required=False, default=None),
        A("--dry-run", action="store_true", help="say what would go out of the page's record with it (rows as printed, hand boxes, printed forms, figures) and do nothing"),
        A("--reading", metavar="ID", help="retire one kept reading of the element (a failed trial): recompare, vote and readings leave it out"),
        A("--undo", action="store_true", help="put a retired element back in use"), by=True)
    cmd("split-column", cmd_split_column, "a column printed without rules read as one ('1 4.1 4.0 3.9') set out in the columns it is printed in "
        "(a correction event); or kept as one (--keep-as-one), or moved to the element that holds its block (--moved-to)", REF, A("col"),
        A("--into", metavar="A,B,C", help="the new column ids, left to right"), A("--names", metavar="A,B,C", help="their names (default the ids)"),
        A("--by-space", action="store_true", help="each cell's figures set apart by space, in order (the default)"),
        A("--by-words", action="store_true", help="a cell with fewer figures: each under the column its word on the page stands in"),
        A("--short", choices=("right", "left"), help="a cell with fewer figures: they stand at the right (or left) end"),
        A("--header", action="append", metavar='"^N TEXT = a..b"', help="a printed header cell over the new columns (repeat)"),
        A("--keep-as-one", action="store_true", help="the column is one printed column: record why (--reason), checks raise nothing"),
        A("--moved-to", metavar="REF", help="the column is a block of its own, read as this element: it leaves this table"),
        A("--seen", help="what the page shows"), A("--reason"), by=True)
    cmd("rename-column", cmd_rename_column, "give a column the right name", REF, A("old", nargs="?"), A("new", nargs="?"),
        A("--map", help="several at once: old=new,old=new"), A("--reason", required=True), by=True)
    cmd("drop", cmd_drop, "take out a row that is not printed as a row", REF, A("--reason", required=True),
        A("--seen", required=True, help="what the page shows there"),
        A("--through", metavar="ROW", help="drop every row from REF's row through this one"), by=True)
    cmd("unsure", cmd_unsure, "figure cells where a reader could not make out a character: PaddleOCR-VL's probability of each character on a crop, the page OCR's confidence (R113)", REF,
        A("--at-least", type=float, default=0.10, help="a place is unsure when the other characters the model weighed there add up to this (default 0.10)"),
        A("--below", type=float, default=0.80, help="the page OCR's word is unsure under this confidence (default 0.80)"),
        A("--words-only", action="store_true", help="only the page OCR's confidence (no GPU)"), A("--json", action="store_true"))
    cmd("repeat", cmd_repeat, "repeat marks ('the same as above': », \", do., idem): how each is read; or say that one is not a repeat mark, or what it stands for (R94)", REF,
        A("--col", help="the marks of this column (with --not or --reset)"), A("--not", dest="no", action="store_true", help="not a repeat mark: it means what it prints"),
        A("--stands-for", metavar="VALUE", help="this cell's mark stands for VALUE"), A("--reset", action="store_true", help="back to dig-a's reading"),
        A("--seen", help="what is literally printed, and what shows it"), by=True)
    cmd("key", cmd_key, "correct a footnote key set aside beside a figure", REF,
        A("--set", metavar="KEY", help="the key printed beside the figure, e.g. '3)'"),
        A("--remove", action="store_true", help="no key is printed there"),
        A("--seen", required=True, help="what is literally printed"), by=True)
    cmd("note", cmd_note, "attach a remark to a cell or row", REF, A("--text", required=True),
        A("--withdraw", metavar="nN", help="withdraw an earlier note (e.g. one put on the wrong cell); --text says why"), CITES, by=True)
    from . import askcli               # R55: coverage-note, gazetteer, ask (docs/queries.md)
    askcli.register(cmd, A)
    cmd("cite", cmd_cite, "R52/R36: link a doubt or note to the print it rests on (REF --issue iNNN | --note-n N --cites …); BOOK --backfill links explanations that "
        "name a footnote; BOOK --marks: footnote marks linked to their footnotes (R36); BOOK --uncited: explanations naming the print with no citation",
        A("ref", nargs="?", help="an element, or a book (every book when omitted, for --backfill/--marks/--uncited)"), A("--issue"),
        A("--note-n", type=int, metavar="N", help="the note's event number (dig-a log)"), CITES,
        A("--backfill", action="store_true"), A("--marks", action="store_true"), A("--uncited", action="store_true"),
        A("--dry-run", action="store_true"), A("--list", action="store_true", help="each item, not only the counts"), by=True)
    cmd("issues", cmd_issues, "open doubts", A("source", nargs="?", help="a book, or SLUG/pN, SLUG/pN/PART"),
        A("where", nargs="?", help="pN, pN-M or pN/PART of the book named"),
        A("--page", type=int, action="append", help="only this pdf page (repeatable; to check one element's own arithmetic instead, "
          "`dig-a check SLUG/pN/ELEMENT`, which takes no --page)"), A("--all", action="store_true", help="settled ones too"),
        A("--decided", action="store_true", help="only open doubts that carry a working decision (dig-a decide)"),
        A("--why", metavar="CODE[,CODE]", help="only doubts whose why codes include one of these (dig-a reasons)"),
        A("--use-printed", action="store_true", dest="use_printed", help="only doubts whose value to use is what the cell prints"))
    cmd("log", cmd_log, "everything that happened to an element", REF)
    cmd("structure", cmd_structure, "a table's printed structure (header cells, row roles, spans): show it, --propose one, --apply a file", REF,
        A("--propose", action="store_true", help="propose a structure from the column names, labels and pinned boxes, to review and apply"),
        A("--apply", metavar="FILE", help="apply a structure file (lines '^N text = a..b', 'role rNNN ROLE [wide]', 'span rNNN a..b [centre] [through rMMM]', 'nospan rNNN col')"),
        A("--seen", help="with --apply: what the page shows"),
        A("--backfill", action="store_true", help="REF a book: the tables of its done units with no recorded header (R1 backfill), oldest first"),
        A("--limit", type=int, default=10, help="with --backfill: how many to list"), by=True)
    cmd("role", cmd_role, "record what a row is: section, item, data, subtotal, total, carried, note, units, head (column heads printed "
        "in the body for the lines below it: no data line) ('-' clears)", REF,
        A("--as", dest="role", required=True, choices=list(structure.ROLES) + ["-"]), A("--wide", action="store_true", help="its label spans the full width"),
        A("--through", metavar="ROW", help="every row from REF's row through this one"), A("--reason"), by=True)
    cmd("span", cmd_span, "record one printed value across several columns or down several lines (REF/row/first column), or clear it", REF,
        A("--to", metavar="COLUMN", help="the last column it is printed across"),
        A("--down", metavar="ROW", help="the last line it is printed down to (a brace, a figure printed once for several lines)"),
        A("--align", help="centre, left or right, where it matters"),
        A("--seen", required=True, help="what the page shows"), A("--clear", action="store_true"), A("--reason"), by=True)
    cmd("header", cmd_header, "set or remove printed header cells ('^1 COMMERCE GÉNÉRAL = cg_brut..cg_val')", REF,
        A("--set", action="append", metavar="LINE"), A("--remove", action="append", metavar="LINE"), A("--reason"),
        A("--none", metavar="WHY", help="the table is printed with no column head: say what the page shows"), by=True)
    cmd("export", cmd_export, "write an element as CSV whose rows name where they came from", REF, A("--out", required=True))
    cmd("stale", cmd_stale, "has the source moved on since these files were exported?", A("files", nargs="+"))
    cmd("render", cmd_render, "write a readable summary page of a source", SRC)
    return p


TEXT_OPTIONS = {"--change", "--prompt-note", "--expects", "--add", "--tol", "--expect", "--to", "--seen", "--note", "--reason", "--text", "--hint", "--decision", "--use", "--what", "--result", "--set", "--method"}


def _dashed_values(argv: list[str]) -> list[str]:
    """`--expect -12,5` and `--to -` are values, not options (argparse only takes '-5' and '-'): join them as --opt=value."""
    out, i = [], 0
    while i < len(argv):
        t = argv[i]
        if t in TEXT_OPTIONS and i + 1 < len(argv) and argv[i + 1].startswith("-") and not argv[i + 1].startswith("--"):
            out.append(f"{t}={argv[i + 1]}")
            i += 2
        else:
            out.append(t)
            i += 1
    return out


def main(argv=None) -> int:
    if threading.current_thread() is threading.main_thread():      # signals are set only there (main may be called from a thread)
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    argv = _dashed_values(list(sys.argv[1:] if argv is None else argv))
    from . import runner
    try:
        argv, as_maintainer = runner.pop_maintainer(argv)
    except FolioError as e:
        print(f"dig-a: {e}", file=sys.stderr)
        return 1
    a = parser().parse_args(argv)
    try:
        runner.gate_check(a, argv, as_maintainer)    # R57: a command that changes a book runs inside a harness run (one place, here)
        rc = a.fn(a)
    except FolioError as e:
        print(f"dig-a: {e}", file=sys.stderr)
        return 1
    return rc if isinstance(rc, int) else 0


if __name__ == "__main__":
    sys.exit(main())
