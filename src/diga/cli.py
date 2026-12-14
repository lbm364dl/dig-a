"""dig-a (DIGitize Anything): from scanned pages to structured data, traced to the print. Documents that agents can
find their way through, read on demand, doubt, and repair at the source (the command is `dig-a` or `diga`)."""
from __future__ import annotations

import argparse
import datetime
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

from . import argforms, needs
from . import contents, names, purpose, structure, checks, explain, facts, filelock, lib, numfmt, pdf, pin, printed, readers, reasons, slips, words
from . import settles as settles_mod
from .purpose import common
from .element import Element, all_elements, held_by_restoring, is_low, last_doubt_of_held, reviewer_words, with_restored, table, differences, differences_in_figures, from_csv, from_lines, from_text_lines, label_of, to_csv
from .lib import DigaError, Ref
from .items import working_copy

OUT: dict = {}


def say(*lines):
    for l in lines:
        print(l, flush=True)       # flush: a long step (benchmark, recheck) must show progress when its output goes to a file


# ---- sources ---------------------------------------------------------------

def _link_or_copy(path: Path, dest: Path) -> str:
    """`add --link`: a symbolic link where the system allows one (POSIX; Windows only with the privilege or developer mode),
    else a hard link (same volume), else a copy. Says what it did when it is not the symbolic link that was asked for."""
    try:
        os.symlink(path, dest)
        return ""
    except (OSError, NotImplementedError):
        pass
    try:
        os.link(path, dest)
        return f"linked {dest.name} as a hard link (a symbolic link is not permitted here)"
    except OSError:
        shutil.copy2(path, dest)
        return f"copied {dest.name} ({path.stat().st_size / 1e6:.1f} MB): neither a symbolic nor a hard link is possible here"


def cmd_add(a):
    by, path = lib.who(a.by), Path(a.file).expanduser().resolve()
    sha = lib.sha256_file(path)
    root = lib.home()
    for d in (root / "sources").glob("*/source.json"):
        if lib.read_json(d)["sha256"] == sha:
            raise DigaError(f"this file is already registered as '{d.parent.name}'")
    slug = lib.slugify(a.slug or path.stem).replace("_", "-")
    sdir = root / "sources" / slug
    if sdir.exists():
        raise DigaError(f"'{slug}' is taken by another file; choose another --slug")
    dest = root / "blobs" / f"{sha}.pdf"
    dest.parent.mkdir(parents=True, exist_ok=True)
    linked = ""
    if not dest.exists():
        if a.link:
            linked = _link_or_copy(path, dest)
        else:
            shutil.copy2(path, dest)
    d = pdf.describe(dest)
    lib.write_json(sdir / "source.json", {
        "slug": slug, "sha256": sha, "bytes": path.stat().st_size, "original_filename": path.name,
        "obtained_from": a.source, "added": lib.now(), "by": by, "pdf_pages": d["pdf_pages"],
        "text_layer": d["text_layer"], "facts": {}})
    for b in d["bookmarks"]:
        lib.append_jsonl(sdir / "map.jsonl", lambda ex, b=b: {
            "id": lib.next_map_id(ex), "kind": "section", "label": None, "title": b["title"], "printed_page": None,
            "pdf_pages": [b["pdf_page"]], "basis": "the PDF's own bookmarks", "by": by, "at": lib.now()})
    (sdir / "notes.md").write_text(f"# What readers have learned about {slug}\n\n", encoding="utf-8")
    if linked:
        say(linked)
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


def cmd_series(a):
    """R136: which books of the library belong together (editions and volumes of one series), and how dig-a knows."""
    from . import series as S
    if a.source:
        s = lib.source(a.source)
        sr = S.of(s["slug"])
        m = S.members(s["slug"])
        say(f"{s['slug']}: series {sr['name'] or '(none)'} ({sr['how']}: {sr['basis']})"
            + (f"; with {', '.join(m)}" if m else "; no other book of the library is in it"))
        say(f"  search them all: dig-a find {s['slug']} \"PATTERN\" --series"
            + ("; a wrong series: dig-a fact SLUG series NAME (or none) --basis \"…\"" if sr["how"] == "inferred" else ""))
        return
    for name, slugs in sorted(S.groups().items()):
        hows = {S.of(x)["how"] for x in slugs}
        say(f"{name}  ({'/'.join(sorted(hows))}): {', '.join(slugs)}")


def cmd_stream(a):
    """R133 (first part): read what the book's reading plan asks and is not read yet, with no agent; --dry-run: what is missing, by unit."""
    from . import stream as S
    s = lib.source(a.source)
    entries = S.load(s["slug"], a.spec)
    pages = set(range(a.pages[0], (a.pages + a.pages[:1])[1] + 1)) if a.pages else None
    tasks = S.todo(s["slug"], entries, pages)
    need = [t for t in tasks if t["need"]]
    say(f"{s['slug']}: the reading plan names {len({t['page'] for t in tasks})} pages ({len(entries)} entries); "
        f"{sum(t['need'] for t in need)} readings missing on {len({t['page'] for t in need})} pages")
    wit = [t for t in need if t.get("role") == "witness"]
    if wit:
        say(f"  of them {sum(t['need'] for t in wit)} by witnesses ({', '.join(sorted({t['reader'] for t in wit}))}), read after each page's "
            f"base ({', '.join(sorted({t['reader'] for t in tasks if t.get('role') == 'base'}))})"
            + (", as trial readings: compared, no doubt opened by them" if any(not t["doubts"] for t in wit) else ""))
    if not a.dry_run:
        vlm_readers = sorted({str(t.get("reader")) for t in need if str(t.get("reader") or "").startswith("vlm")})
        if vlm_readers:
            from . import relay
            for r in vlm_readers:
                relay.need_up(f"dig-a stream {s['slug']}", reader=r)
    if a.dry_run or not need:
        units = S.ready(s["slug"], entries)
        rd = [u["id"] for u in units if u["in_plan"] and not u["missing"]]
        say(f"units with every page read as the plan asks: {len(rd)} of {sum(1 for u in units if u['in_plan'])} the plan covers"
            + (f" ({', '.join(rd[:20])}{' …' if len(rd) > 20 else ''})" if rd else ""))
        for u in [u for u in units if u["missing"]][:40]:
            say(f"  {u['id']}: pdf {', '.join(str(p) for p in u['missing'][:8])} not read yet ("
                + "; ".join(f"p{p} {', '.join(w)}" for p, w in list(u['why'].items())[:3]) + ")")
        off = [u["id"] for u in units if not u["in_plan"]]
        if off:
            say(f"  units whose pages the plan does not name (read as their brief says): {', '.join(off[:20])}{' …' if len(off) > 20 else ''}")
        if not a.dry_run:
            say("nothing to read")
        return
    got = S.run(s["slug"], entries, a.parallel, pages, say=say)
    say(f"read {got['done']} readings in {got['secs']} s; {got['failed']} reads failed (the book's cache stream.jsonl has each)")


def cmd_book_extract(a):
    """Run zero-cloud whole-book deterministic extraction and quality triage."""
    from . import book_extract as BE

    res = BE.run_book_extract(
        a.slug,
        pages_spec=a.pages,
        canary=a.canary,
        workers=a.workers,
        force=bool(a.force),
        skip_blocks=bool(a.skip_blocks),
        skip_structure=bool(a.skip_structure),
        no_layout=bool(a.no_layout),
        report_only=bool(a.report_only),
        dry_run=bool(a.dry_run),
        by=a.by,
        say=None if a.json else say,
    )
    if a.json:
        payload = res.to_dict() if hasattr(res, "to_dict") else res
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    if isinstance(res, dict):
        say(BE.format_dry_run(res))
    else:
        say(BE.format_report(res))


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
    if a.field == "keys" and not printed.parse_form(a.value):
        raise DigaError(f"keys: how the book prints its footnote keys is one of {', '.join(repr(n) for n in printed.FORM_NAMES)} "
                         f"(raised or on the line; bare or with the brackets printed), not {a.value!r}; --basis names the pages and a crop that show it")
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


def _refuse_parens_against_legend(slug: str, d: dict) -> None:
    from . import legend as G
    said = G.book_parens(slug)
    if said is False or "parens" not in d or (d.get("parens") or None) == said:
        return
    e = next(x for x in G.entries(slug) if x.scope.level == "book" and x.mark.key() == "wrap:( )" and not x.nowhere())
    raise DigaError(f"\"parens\": {d.get('parens')!r} disagrees with the book's legend: {G.describe(e)}. The legend is the one place "
                     f"that says what a figure in parentheses is: leave \"parens\" out of --set (the sums read it from the legend), or "
                     f"drop the entry first if the book says otherwise (dig-a legend {slug} --drop {e.id} --reason \"…\")")


def cmd_numbers(a):
    """How a book prints its figures (R80, numfmt.py): its declaration in source.json "numbers", what given strings read as, and on a
    page, the cells read as a number and those that look like a figure but state none. --set declares the format (with --basis)."""
    slug = lib.Ref.parse(a.source).slug
    sdir = lib.source_dir(slug)
    if a.set is not None:
        if not a.basis:
            raise DigaError("--set needs --basis: what on which pages shows how the book prints its figures")
        try:
            d = json.loads(a.set)
        except ValueError as e:
            raise DigaError(f"--set takes JSON, e.g. '{{\"thousands\": [\".\"], \"parts\": [{{\"mark\": \"$\", \"radix\": 1000}}]}}': {e}")
        new = numfmt.declared({"numbers": d})        # refuses what it does not know
        _refuse_parens_against_legend(slug, d)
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
        raise DigaError("--rates is CELL=BASE*RATE: column ids of the book's tables (importancia=valor_mercadoria*taxa), RATE a column "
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
        raise DigaError("--for REF: a cell, row or table of the book (pN/ELEMENT[/ROW[/COL]])")
    got = waits.map_for(ref.slug, ref)
    say(f"{ref}: row label {got['label']!r}" + (f", under the heading {got['head']!r}" if got.get("head") else "")
        + (f", table {got['name']!r}" if got["name"] else "")
        + f"; {len(got['entries'])} map entries on other pages point at it" + (":" if got["entries"] else
          f" (the map does not name it: look at the book's contents and sections, dig-a map {ref.slug}; then dig-a find {ref.slug} "
          "\"…\" --whole as a helper, whose silence proves nothing)"))
    if got.get("lines"):            # R132: the lines themselves, with their figures: nothing to look up by hand
        from . import across
        say(f"  lines of other parts that print it ({len(got['lines'])}" + (f" of {len(got['lines']) + got['more']}" if got["more"] else "") + "):")
        for x in got["lines"]:
            say(f"    {across.say_line(x)}   ({x['how']})")
        say("    one that prints the figure settles it (--settled-by same:pN/PART/ROW/COL); several items of the row add up to it "
            "(--settled-by sum:THIS=pN/PART/ROW/COL+pN/PART/ROW/COL): the adding up is yours")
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
            raise DigaError(f"{slug} has no unit {a.unit}")
        pages = set(u.get("pages") or [])
    elif ref.page is not None:
        pages = {ref.page}
    if a.backfill:
        if a.write and os.environ.get("DIGA_RUN"):
            from . import runner
            run, _ = runner.active_run()
            if run and run.get("kind") not in ("step", "project"):
                raise DigaError("waits --backfill --write records places on doubts of the whole book: a book or project step does it")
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
            raise DigaError("dropping an item changes nothing else of it: drop it alone (--same-as/--drop), change the other item apart")
        if a.drop is not None and a.reason:
            raise DigaError("the reason once: --drop \"why\", or --same-as mMMM --reason \"why\"")
        m = I.drop_item(a.source, a.item, lib.who(a.by), a.reason or a.drop or "", same_as=a.same_as)
        kids = [x["id"] for x in I.items(a.source).values() if x.get("parent_dropped") == m["id"]]
        say(f"{m['id']} dropped from the map ({m['kind']} · {m['title']})" + (f" as the same as {m['same_as']}" if m.get("same_as") else "")
            + f": {m['drop_reason']}" + (f"; {', '.join(kids)} now shown in {m['same_as']}" if kids else "")
            + (f"; elements and rows part of {m['id']} are shown as parts of {m['same_as']}" if m.get("same_as") else "")
            + "; its history stays in the map's record")
        return
    if a.reason:
        raise DigaError("--reason goes with --same-as (why the item is the same as that one)")
    m = I.update_item(a.source, a.item, lib.who(a.by), parent=a.parent, add_pages=a.add_pages, title=a.title, no_parent=a.no_parent,
                      pages=a.pdf_pages, kind=a.kind)
    say(f"{m['id']}: {m['kind']} · {m['title']}" + (f", in {m['parent']}" if m.get("parent") else "") + f", pdf {m.get('pdf_pages')}")


def cmd_part(a):
    """R61: an element is part of an item (an entry, article, table, section, or the page's furniture), in a role."""
    from . import items as I
    el = Element(Ref.parse(a.ref)).must_exist()
    if a.rows_from_roles:
        return _part_rows_from_roles(a, el)
    if a.rows or a.none or a.of:
        _no_dry_run(a, "part", "--rows-from-roles", "records the part")
    if a.rows:
        rows = I.parse_rows(a.rows, list(el.state()["rows"]))
        span = f"{rows[0]}–{rows[-1]}" if len(rows) > 1 else rows[0]
        if a.none:
            I.set_rows_part(el, rows, None, None, lib.who(a.by))
            say(f"{el.ref}: rows {span} ({len(rows)}) part of no item of their own now (parts of the element's item again)")
            return
        if not a.of:
            raise DigaError("--rows needs --of mNNN (the item these rows make), or --none to take them back")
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
        raise DigaError("--rows-from-roles makes its own items: give --kind and --parent, not --rows or --of")
    if not a.kind:
        raise DigaError("--rows-from-roles needs --kind (what each block is: e.g. the word the print uses for one entry)")
    own = I.part_of(el)
    parent = a.parent or (own or {}).get("item")
    if not parent:
        raise DigaError(f"{el.ref} is part of no item: give --parent mNNN (the item the blocks sit in), or make the element part of "
                         f"one first (dig-a part {el.ref} --of mNNN --as table)")
    known = I.items(el.ref.slug)
    if parent not in known:
        raise DigaError(f"no item {parent} in the map of {el.ref.slug}")
    st = el.state()
    if a.title_col and a.title_col not in {c["id"] for c in st["columns"]}:
        raise DigaError(f"no column {a.title_col} in {el.ref}")
    blocks = I.blocks_from_roles(el, a.rows_from_roles)
    if not blocks:
        raise DigaError(f"no row of {el.ref} has the role {a.rows_from_roles!r} (dig-a show {el.ref} --lines shows the roles)")
    held = I.row_parts(el)
    clash = sorted({held[r]["item"] for b in blocks for r in b["rows"] if r in held}, key=str)
    if clash and not a.dry_run:
        raise DigaError(f"{el.ref}: rows already part of {', '.join(clash)}: take them back first (dig-a part {el.ref} --rows … --none)")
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


def _skim(slug: str, pages: list[int], fresh: bool = False, as_it_comes=None) -> dict[int, dict]:
    """Glance at pages not glanced at before, a few at a time; keep what was seen. `as_it_comes(page, record or None, error, done,
    of)` is told each page as it is seen (a long skim says what it has covered so far: the TDC plan's 578 pages hit a 20-minute
    timeout and printed nothing, though every page seen was kept)."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    known = lib.page_facts(slug)
    todo = [p for p in pages if fresh or p not in known]
    path = lib.source_dir(slug) / "skims.jsonl"

    def one(p):
        try:
            rec = readers.skim(slug, p)
        except DigaError as e:
            return p, None, str(e)
        lib.append_jsonl(path, lambda ex: rec)
        return p, rec, None
    with ThreadPoolExecutor(6) as pool:
        futs = [pool.submit(one, p) for p in todo]
        for k, f in enumerate(as_completed(futs), 1):
            p, rec, err = f.result()
            if as_it_comes:
                as_it_comes(p, rec, err, k, len(todo))
            elif err:
                say(f"  p{p}: could not be skimmed ({err[:120]})")
    known = lib.page_facts(slug)
    return {p: known[p] for p in pages if p in known}


def cmd_skim(a):
    s = lib.source(a.source)
    pages = [p for p in range(a.first, (a.last or a.first) + 1, a.step) if 1 <= p <= s["pdf_pages"]]
    known = lib.page_facts(s["slug"])
    new = [p for p in pages if a.fresh or p not in known]
    line = lambda p, r: f"{s['slug']}/p{p}  {r.get('kind') or '?':8} printed {r.get('printed') or '—':>6}  {r.get('heading') or ''}"
    if len(new) > 6:      # a long skim: what it covers, then each page as it is seen (kept at once: a rerun goes on where this stopped)
        say(f"{len(pages)} pages: {len(pages) - len(new)} glanced at before, {len(new)} to glance at now, six at a time; each page is "
            f"kept as it is seen and printed below as it comes, so a skim cut short loses nothing (run it again: it goes on)")

        def tell(p, rec, err, k, of):
            say(f"  [{k}/{of}] " + (f"p{p}: could not be skimmed ({err[:120]})" if err else line(p, rec or {})))
        got = _skim(s["slug"], pages, a.fresh, as_it_comes=tell)
        say(f"in all: {len(got)} of {len(pages)} pages known")
        for p in sorted(set(pages) - set(new)):
            if p in got:
                say(line(p, got[p]))
    else:
        for p, r in _skim(s["slug"], pages, a.fresh).items():
            say(line(p, r))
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
        raise DigaError(f"'{printed}' is not a page number")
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
        raise DigaError(f"could not find printed page {a.printed}; dig-a sheet / dig-a skim around where it should be")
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
        raise DigaError(f"no column '{spec}' in {el.ref}: its columns are {', '.join(cols)} (or give a position, e.g. 1 or -1; "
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
    import concurrent.futures as _cf
    import time
    jobs = []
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
        jobs.append((en, todo))

    def _run_en(en, todo):
        t = time.time()
        say(f"{en}: {len(todo)} pages at {dpi} dpi" + (f" on the {words.paddle_device().upper()}, tiled" if en == "paddle"
                                                       else f" on the CPU (models {words.rapid_models(slug)})"))
        got = (words.run_paddle_words(slug, todo, dpi, say) if en == "paddle" else words.run_rapid_words(slug, todo, dpi, a.workers, say))
        say(f"{en}: {len(got)} of {len(todo)} pages in {time.time() - t:.0f}s")

    if len(jobs) > 1:
        with _cf.ThreadPoolExecutor(max_workers=len(jobs)) as ex:
            futs = [ex.submit(_run_en, en, todo) for en, todo in jobs]
            for f in futs:
                f.result()
    else:
        for en, todo in jobs:
            _run_en(en, todo)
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
    name = words.resolve_layout_model(a.model)
    backend, how = words.layout_backend(name)
    effective_model = "diga-layout" if backend == "diga-layout" else name
    todo = [p for p in pages if a.force or (words.load_layout(slug, p) or {}).get("model") != effective_model]
    if todo:
        if backend:
            say(f"layout {effective_model}: {len(todo)} pages, {how}")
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
        if not sm or sm["kind"] != "table" or sm["retired"] or sm["element"] in ("head", "footnotes", "marks") or working_copy(sm["element"]):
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


PIN_ENTRY = ("an object with row, col, box|boxes|why|figures (or label FIRST..LAST and box|boxes|why, for a label a gather holds; "
             "or mark FIRST..LAST and box, for where a recorded brace is printed)")


def _pin_entry_problem(d, st, el=None) -> str | None:
    """What makes one entry of a `pin --from-file` file unusable before anything is recorded (c012): not an object, no row or column,
    none of box|boxes|why|figures, a row or column the element does not have. None: the entry goes to the setters as before."""
    if not isinstance(d, dict):
        return f"{type(d).__name__} {json.dumps(d, ensure_ascii=False)[:40]}: expected {PIN_ENTRY}"
    if "label" in d:
        g = next((g for g, _ in pin.label_points(st) if g["id"] == d["label"]), None)
        if g is None:
            return (f"label {d['label']!r}: no label held over those lines (its id is FIRST..LAST: "
                    f"{', '.join(g['id'] for g, _ in pin.label_points(st)) or 'none here'})")
        if not any(k in d for k in ("box", "boxes", "why")):
            return f"label {d['label']} has none of box, boxes, why"
        d["row"], d["col"] = g["rows"][0], pin.LABEL_KEY + g["id"]
        return None
    if "mark" in d:
        g = next((g for g in structure.gathers(st) if g["id"] == d["mark"] and g.get("marks")), None)
        if g is None:
            return f"mark {d['mark']!r}: no recorded mark over those lines (dig-a brace … --mark records one first)"
        if "box" not in d:
            return f"mark {d['mark']} needs its box (a mark's box is optional: give one only where you drew it)"
        d["row"], d["col"] = g["rows"][0], pin.MARK_KEY + g["id"]
        return None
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
        raise DigaError(f"a file of boxes is a JSON list of entries ({PIN_ENTRY}) or an object of ROW/COL keys, not a {type(data).__name__}")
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
        raise DigaError("--from-file and --reviewed take an element: SLUG/pN/ELEMENT")
    el = Element(ref).must_exist()
    who = lib.who(a.by)
    if getattr(a, "from_file", None):
        try:
            data = json.loads(Path(a.from_file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise DigaError(f"{a.from_file}: not a JSON file of boxes ({e})")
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
                except (DigaError, TypeError, ValueError) as e:
                    bad.append(f"#{i} {row}/{col} pictures: {e}")
                if bx is None and not parts and not d.get("why"):
                    continue
            try:
                if parts:                 # a text printed in pieces (a caption that goes on at the top of the next column): every piece
                    parts = [[float(x) for x in p] for p in parts]
                    if any(not (len(p) == 4 and 0 <= p[0] < p[2] <= 1000 and 0 <= p[1] < p[3] <= 1000) for p in parts):
                        raise DigaError(f"boxes {parts} are not [x0, y0, x1, y1] in permille of the page")
                    bx = [min(p[0] for p in parts), min(p[1] for p in parts), max(p[2] for p in parts), max(p[3] for p in parts)]
                if bx is None:
                    pin.set_unplaced(el, row, col, d.get("why") or "", who)
                    n_why += 1
                    continue
                bx = [float(x) for x in bx]
                if not (len(bx) == 4 and 0 <= bx[0] < bx[2] <= 1000 and 0 <= bx[1] < bx[3] <= 1000):
                    raise DigaError(f"box {bx} is not [x0, y0, x1, y1] in permille of the page")
                extra = {"src": "agent-file", **({"note": str(d["how"])[:200]} if d.get("how") else {}),
                         **({"parts": parts} if parts and len(parts) > 1 else {}),
                         **({"confirmed": str(d["confirmed"])[:200]} if d.get("confirmed") else {})}
                multi = parts and len(parts) > 1 or (cs and bx[3] - bx[1] > 2.2 * cs[1])
                if a.fit and not multi and not col.startswith((pin.LABEL_KEY, pin.MARK_KEY)):   # a box of several lines or pieces is kept as given: the fit would shrink it to one run of ink
                    try:
                        bx, extra["fit"] = _fit_hand(el, row, col, bx, quiet=True)
                        n_fit += 1
                    except DigaError:
                        pass
                pin.set_agent_box(el, row, col, bx, who, **extra)
                n_box += 1
            except (DigaError, TypeError, ValueError) as e:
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
        from . import guide as G
        G.check_reviewed(str(el.ref))
        ev = pin.review_placement(el, a.reviewed, who)
        say(f"{el.ref}: placement reviewed at v{ev['version']} ({ev['boxed']} boxed, {ev['unplaced']} unplaced)")
    elif not pl["missing"]:
        say(f"look at it on the page (dig-a view {el.ref} --cells), then: dig-a pin {el.ref} --reviewed \"what you looked at, what you found\"")


# the entry that keeps a right box flagged as suspect needs that box too (a --from-file entry is a box given by hand)
FAULTS_HINT = ("look: dig-a view REF --cells; fix: dig-a pin REF --from-file FILE, or REF/ROW/COL --box; a right box flagged as suspect: "
               "its entry in the file with the box (dig-a pin REF/ROW/COL --status prints the stored one) and \"confirmed\": \"why\"")


def cmd_pin(a):
    ref = Ref.parse(a.ref).need("page")
    if getattr(a, "sheet", False) or getattr(a, "right", None):
        return _pin_rules(a, ref)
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
            est = pl.get("estimated") or {}
            lines = ([f"no box and no reason: {m}" + (f" (the pin could not fit it to the print: {est[m]}; where it is printed, "
                                                      f"dig-a pin {el.ref}/{m} --auto --fit)" if m in est else "") for m in pl["missing"]]
                     + [f"off the page: {m}" for m in pl["off_page"]]
                     + [f"suspect: {m}" for m in pl["suspect"]] + [f"picture with no box: {m}" for m in pl["pictures_missing"]]
                     + [f"picture box: {m}" for m in pl.get("pictures_off") or []]
                     + ([] if pl["reviewed"] or pl["missing"] else ["nobody looked at the boxes since they last changed"]))
            n += len(lines)
            lines += [f"for you to look at (not refused): {h['said']}" for h in pl.get("header_small") or []]
            say(f"{el.ref}: {pl['boxed']} cells boxed, {pl['unplaced']} unplaced with a reason" + ("; nothing to fix" if not lines else ""))
            for ln in lines:
                say(f"  {ln}")
        say(f"{n} placement faults" + (f" ({FAULTS_HINT})" if n else ""))
        from . import boxrules as BR
        if BR.on_for(ref.slug, None):
            for el in els:
                if el.state()["rows"] and not el.state().get("retired"):
                    for ln in _rules_lines(el, BR.asked(el)):
                        say(f"  box rules: {ln}")
        return
    if ref.row and ref.col and a.status and not a.box and not a.clear and not getattr(a, "auto", False):
        el = Element(ref).must_exist()
        side = pin.load(el)
        c = next((x for x in (side or {}).get("cells") or [] if x.get("row") == ref.row and x.get("col") == ref.col), None)
        if not c:
            say(f"{ref}: no box stored" + ("" if side else f" ({el.ref} is not pinned)"))
            return
        say(f"{ref}: box {' '.join(f'{v:.1f}' for v in c['box']) if c.get('box') else '(none)'} ({c.get('status')}, {c.get('how')})"
            + (f", the page's word {c['token']!r}" if c.get("token") else "") + ("  [STALE: the element changed since]" if side.get("stale") else ""))
        return
    if ref.row:                       # a box given by hand for one cell wins over every token
        el = Element(ref).must_exist()
        if not ref.col:
            cols = el.state().get("columns") or []
            if len(cols) == 1:
                ref = Ref(ref.slug, ref.page, ref.element, ref.version, ref.row, cols[0]["id"])
        if not ref.col or not a.box and not a.clear and not getattr(a, "auto", False):
            raise DigaError("a hand box is for one cell: dig-a pin SLUG/pN/ELEMENT/ROW/COL --box X0 Y0 X1 Y1, or --auto (from its row and column), "
                             "or --clear to take it back")
        if getattr(a, "auto", False) and not a.box and not a.clear:
            side = pin.load(el)
            if not side or side["stale"]:
                raise DigaError(f"{el.ref} is not pinned at its current version: dig-a pin {el.ref.slug}/p{el.ref.page}/{el.ref.element} first")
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
        polys = pin.reading_cell_polys(el, st, rid)
        pics = pin.reading_cell_pictures(el, st, rid)
        for (row, col), bs in pics.items():          # the pictures the reading boxed inside its text (▣)
            pin.set_pictures(el, row, col, bs, lib.who(a.by), src=f"reading:{rid}")
        if pics:
            say(f"{el.ref}: boxes of {sum(len(b) for b in pics.values())} pictures in the text recorded from reading {rid}")
        if not got and pics:
            return
        if not got:
            raise DigaError(f"reading {rid} of {el.ref} returned no box for any cell that stands now")
        who = lib.who(a.by)
        if not a.fit:
            pin.pin_from_reading(el, by=who, st=st, rid=rid)
            say(f"{el.ref}: {len(got)} cell boxes from reading {rid} recorded"
                f". They count as boxed by the reading, not traced; dig-a pin {el.ref} shows them")
            return
        n, fitted, failed = 0, 0, []
        for (row, col), bx in sorted(got.items()):
            extra = {}
            try:
                bx, extra["fit"] = _fit_hand(el, row, col, bx, quiet=True)
                fitted += 1
            except DigaError as e:
                failed.append(f"{row}/{col}: {e}")
            pin.set_agent_box(el, row, col, bx, who, src=f"reading:{rid}", **extra)
            n += 1
        if pin.load(el, st) is None or rid == st["base"]:
            pin.pin_from_reading(el, by=who, st=st, rid=rid)
        say(f"{el.ref}: {n} cell boxes from reading {rid} recorded" + (f", {fitted} fitted to the ink" if a.fit else "")
            + (f"; not fitted (kept as the reading gave them): {'; '.join(failed[:6])}" if failed else "")
            + f". They count as boxed by the reading, not traced; dig-a pin {el.ref} shows them")
        return
    els = [Element(ref).must_exist()] if ref.element else _live_tables(ref.slug, ref.page, None)
    # notes, footnotes and heads, typed as text or as a table of words (key | text), are pinned line by line (c113)
    texts = [] if ref.element or a.status else [e for e in all_elements(ref.slug, pages=[ref.page])
                                                if e.state()["rows"] and pin.text_like(e, e.state()) and not working_copy(e.ref.element)]
    els = [e for e in els if not (e.ref.element and pin.text_like(e, e.state()))] if not ref.element else els
    if ref.element and pin.text_like(els[0], els[0].state()):
        texts, els = els, []
    use_reading_refs: set[str] = set()
    if not a.ocr and not a.engine and not a.status:
        for el in els:
            st_el = el.state()
            if st_el["rows"] and st_el.get("kind") == "table" and pin.reading_evidence(el, st_el)["has_cell_boxes"]:
                use_reading_refs.add(str(el.ref))
    need_ocr = bool(texts or any(el.state()["rows"] and str(el.ref) not in use_reading_refs for el in els))
    if a.ocr or (not a.status and need_ocr and words.load_words(ref.slug, ref.page) is None):
        # a page never OCRed is OCRed first (French c125: `dig-a ocr` had to be run by hand before every pin; R5)
        if not a.ocr:
            say(f"{ref.slug}/p{ref.page} has no word boxes yet: running dig-a ocr on it first")
        cmd_ocr(argparse.Namespace(source=ref.slug, pages=[str(ref.page)], engine=a.engine, force=False, rough=False, dpi=None, workers=4))
    for el in texts:      # R2: notes, footnotes and heads get the box of the printed lines that spell each of their lines
        try:
            side = pin.pin_text(el, words.parse_engines(a.engine) if a.engine else None, a.by)
        except DigaError as e:
            say(f"{el.ref}: {e}")
            continue
        say(f"{el.ref} v{side['version']}: {side['rows_placed']} of {side['rows']} text lines boxed on the printed lines that spell them")
    if not els:
        if texts:
            return
        raise DigaError(f"no table element at {ref}")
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
            if str(el.ref) in use_reading_refs:
                side = pin.pin_from_reading(el, by=lib.who(a.by))
            else:
                side = pin.pin_element(el, words.parse_engines(a.engine) if a.engine else None, a.by)
        except DigaError as e:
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


def _rules_lines(el, ask) -> list[str]:
    out = []
    for (r, k) in sorted(ask["not_a_box"]):
        out.append(f"{el.ref}/{r}/{k}: its box is the grid's estimate, not a box: place it (dig-a pin {el.ref}/{r}/{k} --box X0 Y0 X1 Y1 --fit, "
                   "or --auto --fit) or say why not (a null box with \"why\" in --from-file)")
    for (r, k), w in sorted(ask["flagged"].items()):
        out.append(f"{el.ref}/{r}/{k}: " + "; ".join(f"{n.replace('_', ' ')}: {why}" for n, why in w))
    for (r, k), w in sorted(ask["advice"].items()):
        out.append(f"{el.ref}/{r}/{k} (advice, not refused): " + "; ".join(f"{n.replace('_', ' ')}: {why}" for n, why in w))
    return out


def _pin_rules(a, ref):
    from . import boxrules as BR
    from . import guide as G
    if getattr(a, "right", None):
        if not (ref.row and ref.col):
            raise DigaError("--right is for one cell: dig-a pin SLUG/pN/ELEMENT/ROW/COL --right \"what the crop shows\"")
        el = Element(Ref(ref.slug, ref.page, ref.element)).must_exist()
        ev = BR.confirm(el, ref.row, ref.col, a.right, lib.who(a.by))
        say(f"{ref}: its box is recorded right as it is, from crop {ev['n']} of {ev['sheet']}; a later change to its box asks again")
        return
    els = [Element(Ref(ref.slug, ref.page, ref.element)).must_exist()] if ref.element else list(all_elements(ref.slug, pages={ref.page}))
    made = 0
    for el in els:
        st = el.state()
        if not st["rows"] or st.get("retired") or working_copy(el.ref.element):
            continue
        ask = BR.asked(el)
        for ln in _rules_lines(el, ask):
            say(ln)
        if not ask["flagged"]:
            say(f"{el.ref}: no box the rules flag is left to fix or confirm")
            continue
        for rec in BR.make_sheets(el, ask["flagged"]):
            G.log("box_sheet", sheet=rec["sheet"], ref=str(el.ref))
            made += 1
            nums = ", ".join(f"{v['n']}={c}" for c, v in rec["cells"].items())
            say(f"{el.ref}: crops {nums} in {rec['sheet']}")
    if made:
        say("open each sheet and look at every crop: the red box is the cell's, the blue ones its neighbours'. Then, for each cell, as its "
            "own command: fix a wrong box (dig-a pin REF/ROW/COL --box X0 Y0 X1 Y1 --fit) or say it is right as it is "
            "(dig-a pin REF/ROW/COL --right \"what you see\")")


def cmd_box_trial(a):
    from . import boxtrial as BT
    if a.score:
        key = json.loads(Path(a.score[0]).read_text(encoding="utf-8"))
        verdicts = json.loads(Path(a.score[1]).read_text(encoding="utf-8"))
        for arm, n in sorted(BT.score(key, verdicts).items()):
            say(f"{arm}: {n['units']} units, planted {n['planted']}, caught {n['caught']}, missed {n['missed']}"
                + (f" (flagged by the rules {n['flagged_by_rules']})" if arm == "rules" else "")
                + (f"; sampled real boxes {n['sampled']}, called wrong {n['sampled_wrong']}" if n["sampled"] else ""))
        return
    if not a.source or not a.units or not a.out:
        raise DigaError("dig-a box-trial SLUG UNIT... --out DIR (or --score KEY.json VERDICTS.json)")
    key = BT.make(a.source, a.units, Path(a.out), faults=a.faults, sample=a.sample, seed=a.seed)
    for uid, rec in key["units"].items():
        say(f"{uid} ({rec['arm']} arm): " + ", ".join(f"{ref.split('/', 2)[2]} planted {len(e['planted'])}"
                                                      + (f", {len(e.get('flagged') or [])} flagged" if rec["arm"] == "rules" else "")
                                                      for ref, e in rec["elements"].items()))
    say(f"pictures and key.json in {a.out}; nothing in the library was changed. Give the pictures (not key.json) to a reviewer who did "
        "not do the units; record per element {\"wrong\": [ROW/COL…] from crop sheets, \"wrong_px\": [[x, y]…] on a whole picture, "
        "\"sample_wrong\": [ROW/COL…]}, then dig-a box-trial --score KEY.json VERDICTS.json")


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
    if side and not side["stale"] and pin.isfig(v.strip(), numfmt.of(el.ref.slug, el.ref)) and side.get("grid") is not False:
        try:
            out, fit = pin.fit_box(el, side, row, col, rough)
            if not quiet:
                say(f"fitted to the ink in {[round(x, 1) for x in rough]}: {out} ({fit['glyphs']} glyphs for {fit['digits']} digits)")
            return out, fit
        except DigaError as e:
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
            if not sm or sm["retired"] or not sm["rows"] or working_copy(sm["element"]):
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
    raise DigaError("the order rules are a per-book option now: a book's agent sets \"pin_order\": true in its source.json, with evidence "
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
        try:
            got = explain.attempts(el, dec=dec, tol=tol)
        except DigaError:
            continue
        for i, att in got:
            out["open"] += 1
            if att is None:
                out["stale"] += 1
                continue
            kind = explain.outcome(att)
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
    over, wide = explain.over_pages(el, rst, dec)          # R132: a total whose lines began on a part before is tried on them
    cut = {(r["total"], r["at"]) for r in over}
    rels = over + [r for r in rels if not (r.get("terms") and (r.get("total"), r.get("at")) in cut)]
    own = lambda x, y: el.readings_of_cell(x, y, st)
    return [(i, explain.attempt_doubt(wide, i, rels, dec, side, explain._far_readings(el, st, own) if over else own)) for i in others]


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
    """Bring pages up to the current tools: layout, word boxes and pins (tables, heads, notes, prose), in batches, the GPU taken in
    this run's turn and given up between two pages when another run is owed it (R134).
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
            say("dig-a repin [SOURCE] --run does them in this order (layout and word boxes with what runs here: the GPU in this run's turn, else the CPU; "
                "dig-a ocr and dig-a layout say which as they run); it can be stopped and run again")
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
                    done = words.run_layout(slug, lay, say=say)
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
                        pin.close_reader()      # the second look's worker off the GPU before the next page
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
    say(path.read_text(encoding="utf-8").rstrip())


def cmd_find(a):
    """R136: one book; with --series also the other editions of its series in the library, with --library every book. Each book's
    hits and what of it could be searched are said; a search over other books is kept (cache) for `refs --none` to record."""
    from . import series as _series
    s = lib.source(a.source)
    rx = re.compile(a.pattern, re.I)
    others: list[str] = []
    if getattr(a, "library", False):
        others = [x for x in _series._slugs() if x != s["slug"]]
    elif getattr(a, "series", False):
        sr = _series.of(s["slug"])
        others = _series.members(s["slug"])
        say(f"{s['slug']}: series {sr['name'] or '(none)'} ({sr['how']}: {sr['basis']}); "
            + (f"the other editions in the library: {', '.join(others)}" if others else "no other book of the library is in it")
            + (" (a wrong series: dig-a fact SLUG series NAME --basis \"…\")" if sr["how"] == "inferred" else ""))
    if not others:
        _find_one(a, s, rx, a.pages)
        return
    books = {}
    for slug in [s["slug"]] + others:
        say(f"== {slug}")
        front = getattr(a, "front", None)
        books[slug] = _find_one(a, lib.source(slug), rx, a.pages if slug == s["slug"] else ([1, front] if front else None), quiet_note=slug != s["slug"])
    n_hit = sum(1 for b in books.values() if b["hits"])
    say(f"searched {len(books)} books for /{a.pattern}/: hits in {n_hit} ("
        + ", ".join(f"{k} {b['hits']}" for k, b in books.items() if b["hits"]) + ")" if n_hit else
        f"searched {len(books)} books for /{a.pattern}/: no hit in any")
    short = [f"{k} ({b['of'] - b['pages']} of {b['of']})" for k, b in books.items() if b["pages"] < b["of"]]
    if short:
        say("pages nobody could search: " + ", ".join(short[:12]) + (" …" if len(short) > 12 else "")
            + ": add --whole to read them with the local OCR first (once each; no model tokens)")
    import json as _json
    rec = {"at": lib.now(), "pattern": a.pattern, "scope": "library" if getattr(a, "library", False) else "series", "books": books}
    with open(lib.cache_dir(s["slug"]) / "finds.jsonl", "a", encoding="utf-8") as f:
        f.write(_json.dumps(rec, ensure_ascii=False) + "\n")


def _find_one(a, s: dict, rx, pages, quiet_note: bool = False) -> dict:
    """Search one book; prints its hits. Returns {hits, pages: searched, of}."""
    slug = s["slug"]
    lo, hi = (pages + [pages[0]])[:2] if pages else (1, s["pdf_pages"])
    hits, n = [], 0
    read_pages = set()
    done: list = list(range(lo, hi + 1))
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
        mp = m.get("pdf_pages") or []
        if rx.search(line) and (not pages or any(lo <= p <= hi for p in mp)):
            hits.append((mp[0] if mp else 0, f"{slug}/p{mp[0]}" if mp else f"{slug} map {m['id']} (pdf page not yet found: dig-a map-resolve)", "map", line))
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
        if quiet_note:
            say(f"  searched {len(done)} of {hi - lo + 1} pages" + (f"; {len(missing)} could not be (--whole reads them)" if missing else ""))
        else:
            say(f"note: a scan with no text layer. Searched: the map, {len(lib.page_facts(slug))} skimmed headings, {len(done)} pages of local OCR "
                f"and {len(read_pages)} pages read as text, of {s['pdf_pages']}. "
                + (f"{len(missing)} pages could not be searched: add --whole to read them with the local OCR first (once; no model tokens). " if missing else "Every page was searched. ")
                +
                f"If the map is thin, find and read the contents pages (dig-a sheet, dig-a read … --as contents, dig-a map-from)")
    elif not hits:
        say("  nothing found (text layer)" if quiet_note else "nothing found. The text layer is rough OCR: try a shorter or looser pattern, or read the contents pages")
    return {"hits": len(hits), "pages": len(done), "of": hi - lo + 1}


def _box(a):
    """A box is x0 y0 x1 y1 in permille of the page: 0 is the left/top edge, 1000 the right/bottom edge; or `region:N[+PAD]`, region N of
    the page's stored layout (dig-a layout), padded by PAD permille (8 by default: the trial read tables from V3 boxes + 8).
    Anything else is said plainly (French dev-148: 'box max 1000' showed up as a bare library traceback, and a box in pixels as a blank image)."""
    if not getattr(a, "box", None):
        return None
    given = [t for t in re.split(r"[\s,;]+", " ".join(map(str, a.box)).strip()) if t]      # '40,190,960,930' is the same box (XII-1-c)
    if len(given) == 1:
        m = re.fullmatch(r"region:(\d+)(?:\+(\d+(?:\.\d+)?))?", given[0])
        if not m:
            raise DigaError(f"box {given[0]!r}: give x0 y0 x1 y1 (permille of the page) or region:N from diga layout")
        ref = Ref.parse(a.ref).need("page")
        return words.region_box(ref.slug, ref.page, int(m.group(1)), float(m.group(2) or 8))
    numbers = all(re.fullmatch(r"-?\d+(\.\d+)?", t) for t in given)
    if len(given) != 4 or not numbers:
        from . import guide as G
        n = len(given)
        several = numbers and n > 4 and n % 4 == 0
        cover = (f"{min(float(given[i]) for i in range(0, n, 4)):g} {min(float(given[i]) for i in range(1, n, 4)):g} "
                 f"{max(float(given[i]) for i in range(2, n, 4)):g} {max(float(given[i]) for i in range(3, n, 4)):g}") if several else ""
        raise DigaError(G.teach(
            "--box is one region: four numbers x0 y0 x1 y1 in permille of the page, or region:N (dig-a layout); no command takes "
            "several boxes",
            f"--box {' '.join(given)}: " + (f"{n // 4} boxes given" if several else f"{n} values given, not four numbers"),
            [f"one box that covers them all: --box {cover}",
             "or each region in its own call (read: --as NAME-a, then --as NAME-b; a tall table: reread --bands N)"] if several else
            ["--box X0 Y0 X1 Y1 (spaces or commas between the numbers), or --box region:N"],
            "a table the readers can only take in separate places: read each, and say so in your report's harness: line"))
    b = [float(v) for v in given]
    if any(v < 0 or v > 1000 for v in b):
        raise DigaError(f"box {' '.join(given)}: every value is permille of the page, 0 to 1000 (0 = left/top edge, 1000 = right/bottom edge), "
                         f"not pixels or percent. Clip it to the page: {' '.join(str(round(min(1000.0, max(0.0, v)), 1)).rstrip('0').rstrip('.') for v in b)}")
    if b[0] >= b[2] or b[1] >= b[3]:
        raise DigaError(f"box {' '.join(given)}: the order is x0 y0 x1 y1 (left, top, right, bottom) and x0 < x1, y0 < y1")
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
    labels = [label_of(st["columns"], c, numfmt.of(el.ref.slug, el.ref)) or "(a line with no label)" for c in st["rows"].values()]
    return (f"This page has exactly {len(labels)} printed lines, in this order (as on the facing page {el.ref}; "
            f"the names there may be in another language): " + " | ".join(labels)
            + ". Give one row per line, in this order, even where a line is blank on this page.")


def cmd_read(a):
    ref = Ref.parse(a.ref).need("page")
    from . import guide as G
    G.log("read", ref=f"{ref.slug}/p{ref.page}/{a.name}")
    by = lib.who(a.by)
    el = Element(Ref(ref.slug, ref.page, a.name))
    if el.exists():
        if el.state().get("retired"):
            raise DigaError(f"{el.ref} was retired ({el.state()['retired']}); its name stays with its history. "
                             f"Read under another name (--as {el.ref.element}2), or put it back: dig-a retire {el.ref} --undo --reason …")
        ev = el.events()
        first = next((e for e in ev if e["event"] == "reading"), ev[0])
        last = ev[-1]
        raise DigaError(f"{el.ref} has been read already (first reading by {first.get('by')} on {str(first.get('at'))[:10]}, "
                         f"now v{el.version()}, {len(el.state()['rows'])} rows; last event {last['event']} by {last.get('by')}): "
                         f"look at it with dig-a show, compare rather than read again; dig-a reread {el.ref} adds another reading to compare")
    hint = "\n".join(h for h in ((Path(a.hint_file).read_text(encoding="utf-8").strip() if a.hint_file else None), a.hint, _labels_hint(a.labels_from)) if h) or None
    if getattr(a, "blocks", False):
        return _read_blocks(ref.slug, ref.page, a.name, a.reader or readers.default_reader("text"), _box(a), hint, by, no_tables=a.no_tables)
    if getattr(a, "contents", False):
        return _read_contents(Element(Ref(ref.slug, ref.page, a.name)), a.reader or "vlm", _box(a), hint, by)
    reader = a.reader or readers.default_reader(a.kind)
    import time
    t0 = time.time()
    times = max(1, getattr(a, "times", 1) or 1)
    box_val = _box(a)
    kept = []
    errs = []
    method = None
    cols = rows = notes = None

    def _record_one(res):
        nonlocal method, cols, rows, notes
        if isinstance(res, Exception):
            errs.append(res)
            say(f"  one reading failed: {res}")
            return
        cols, rows, method, notes = res
        if a.labels_from:
            method["labels_from"] = a.labels_from
        if a.number_columns:
            number_columns(cols, rows, method)
        kept.append(el.add_reading(a.kind, cols, rows, method, by, box=box_val, notes=notes))
        _warn_shape(cols, rows, method)

    if times > 1:
        for res in _iter_read_times(reader, ref.slug, ref.page, a.kind, box_val, hint, a.rotate, times):
            _record_one(res)
    else:
        _record_one(readers.read(reader, ref.slug, ref.page, a.kind, box_val, hint, rotate=a.rotate))
    took = time.time() - t0
    if not kept:
        raise errs[0]
    say(f"{el.ref}: read by {method['reader']} ({method.get('model')}), {len(rows)} rows x {len(cols)} columns, {took:.0f} s")
    if len(kept) > 1:
        say(f"  {len(kept)} readings kept: " + ", ".join(f"{r['id']} ({len(r['rows'])} lines x {len(r['columns'])} columns)" for r in kept)
            + f". The first stands as the table only until you choose: dig-a readings {el.ref} aligns them all (--against RID to one of "
            f"them), then dig-a adopt {el.ref} RID --reason … with what you saw")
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
    names_map = {}
    idx_to_new = {}
    for i, c in enumerate(cols):
        new = "label" if i == 0 else f"c{i:02d}"
        old_id = c["id"]
        old_name = c.get("name")
        ids[old_id] = new
        idx_to_new[i] = new
        if old_name is not None and old_name not in names_map:
            names_map[old_name] = new
            names_map[str(old_name).strip()] = new
        if name_label and i == 0:
            c["name"] = "label"
        c["id"] = new

    def _remap_col(k):
        if isinstance(k, int) and k in idx_to_new:
            return idx_to_new[k]
        if k in ids:
            return ids[k]
        if k in names_map:
            return names_map[k]
        ks = str(k).strip()
        return ids.get(ks, names_map.get(ks, k))

    for r in rows:
        r["cells"] = {ids.get(k, k): v for k, v in r["cells"].items()}
        for rk in ("marked", "cell_boxes", "cell_polys", "pictures"):
            if r.get(rk):
                r[rk] = {ids.get(k, k): v for k, v in r[rk].items()}
    for key in ("footnote_keys_moved_out",):
        if method.get(key):
            method[key] = {rid: {ids.get(k, k): v for k, v in marks.items()} for rid, marks in method[key].items()}
    for key in ("confidence", "verified_by"):
        if isinstance(method.get(key), dict):
            remapped = {}
            for k, v in method[key].items():
                if isinstance(k, str) and "/" in k:
                    rid_part, col_part = k.split("/", 1)
                    remapped[f"{rid_part}/{_remap_col(col_part)}"] = v
                else:
                    remapped[k] = v
            method[key] = remapped
    if isinstance(method.get("disagreements"), list):
        new_dis = []
        for d in method["disagreements"]:
            if not isinstance(d, dict):
                new_dis.append(d)
                continue
            nd = dict(d)
            if "col_id" in nd and nd["col_id"] is not None:
                nd["col_id"] = _remap_col(nd["col_id"])
            if "col" in nd and nd["col"] is not None:
                if isinstance(nd["col"], int):
                    if not nd.get("col_id"):
                        nd["col_id"] = _remap_col(nd["col"])
                else:
                    nd["col"] = _remap_col(nd["col"])
                    if not nd.get("col_id"):
                        nd["col_id"] = nd["col"]
            new_dis.append(nd)
        method["disagreements"] = new_dis


def _settled_cells(el: Element, st: dict, diffs: list[dict]) -> dict[tuple, dict]:
    """R131: of the cells a new reading differs on ({row, col, other}), those already settled: {(row, col): aligned.settled(...)}, with
    every kept reading (the new one among them) and the reading's own value as candidates. A table not of figures: none."""
    if st.get("kind") != "table" or not diffs:
        return {}
    from . import aligned
    C = aligned.evidence(el, st)        # R132: the one evidence of the table's cells (its sums over pages and what its doubts name too)
    out = {}
    for x in diffs:
        ev = C.cell(x["row"], x["col"], [x.get("other")])
        if ev and ev["settled"]:
            out[(x["row"], x["col"])] = ev["settled"]
    return out


def _tell_evidence(el: Element, row: str | None, col: str | None, issue: str | None = None, to=None) -> None:
    """R132, told not refused: after a command that holds, decides or closes a doubt on a figure and leaves it for a person, what the
    arithmetic and the other places of the book say of it, with the claim to record."""
    if not (row and col):
        return
    try:
        from . import aligned
        ls = aligned.tell(el, row, col, issue)
    except Exception:          # noqa: BLE001  (evidence is said where it can be worked out; a command never fails for it)
        return
    if ls:
        print(f"[dig-a: the evidence at {el.ref}/{row}/{col}, before it is left for a person]", file=to or sys.stderr)
        for ln in ls:
            print(f"[dig-a]   {ln}", file=to or sys.stderr)


def _compare(el: Element, rd: dict, by: str, figures: bool = False, trial: bool = False, imported: bool = False, quiet_trial: bool = False) -> None:
    st = el.state()
    figures = figures or bool(readers.configured().get(rd["method"]["reader"], {}).get("compare_figures_only"))
    fmt, keys, looked = numfmt.of(el.ref.slug, el.ref), el.keys(st), set(st.get("key_edits") or {})
    d = differences_in_figures(st, rd, fmt, keys, looked) if figures else differences(st, rd, fmt, keys, looked, find_slid=True)
    slid = d.get("slid") or {}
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
        for r, sl in slid.items():
            say(f"    line: {_slid_words(el, st, rd, r, sl)}")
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
    # R131: a new reading adds evidence; where the cell is settled (a sum closes with its value and with no other value read, or
    # someone looked at the print and read it) its difference opens no doubt: `dig-a readings` shows it beside the others
    settled = _settled_cells(el, st, d["diffs"])
    # a line one of the two set a column or two over: one doubt for the line, not one per figure (each would offer a neighbour's
    # figure) and never none (the shift does not say which slid it: the reading, or the table a later reading reads right)
    for r, sl in slid.items():
        on = [x for x in d["diffs"] if x["row"] == r and x["col"] in sl["cols"] and x["doubt"]]
        if not on or all((x["row"], x["col"]) in settled for x in on):
            continue
        iss = el.issue(r, None, _slid_words(el, st, rd, r, sl), by, found_by=f"disagreement:{rd['id']}",
                       detail={"reading": rd["id"], "slid": sl["shift"], "cols": {c: oc for c, oc in sl["cols"].items()},
                               "in_place": {x["col"]: x["other"] for x in on}})
        raised += bool(iss)
    for x in d["diffs"]:
        if (x["row"], x["col"]) in settled or not x["doubt"] or (x["row"] in slid and x["col"] in slid[x["row"]]["cols"]):
            continue
        iss = el.issue(x["row"], x["col"], f"reading {rd['id']} ({rd['method']['reader']}) has '{x['other']}' here: its "
                       f"{', '.join(x['doubt'])} differs", by,
                       found_by=f"disagreement:{rd['id']}", detail={"other": x["other"], "reading": rd["id"], "parts": x["doubt"]})
        raised += bool(iss)
    if settled:
        import collections
        hows = collections.Counter(s["how"] for s in settled.values())
        said_how = {"sum": "a sum", "look": "a look at the print"}
        parts = ", ".join(f"{n} by {said_how[h]}" for h, n in hows.items())
        say(f"  {len(settled)} of the cells it differs on are settled ({parts}): "
            f"no doubt raised there; its values stand beside the others in dig-a readings {el.ref}")
    if imported and not raised:
        say(f"  no doubts raised; `dig-a adopt {el.ref} latest --reason …` makes the file the base")
        return
    if imported:
        say(f"  {raised} disagreement doubts raised, one per cell or row where the file differs from the base. They are not errors yet: "
            f"if the file is the better table, `dig-a adopt {el.ref} latest --reason …` makes it the base and clears them (next time `dig-a import … --adopt REASON` does both); "
            f"otherwise look at the page (dig-a view) and dig-a fix or dig-a confirm")
        return
    say(f"  {raised} issues raised. Two readings disagreeing settles nothing: look at the page (dig-a view), then dig-a fix or dig-a confirm")


def _slid_words(el: Element, st: dict, rd: dict, r: str, sl: dict) -> str:
    """The doubt on a line one reading has set a column or two over against the table (element.slid_lines): which way, and how many
    of its figures stand the same under that shift."""
    from . import printed
    fmt, k = numfmt.of(el.ref.slug, el.ref), sl["shift"]
    theirs = next((x["cells"] for x in rd["rows"] if x["id"] == sl.get("row")), {})
    pairs = [(str(st["rows"][r].get(c) or "").strip(), str(theirs.get(oc) or "").strip()) for c, oc in sl["cols"].items() if oc]
    pairs = [(a, b) for a, b in pairs if a or b]
    same = sum(1 for a, b in pairs if not printed.doubt(printed.read(a, fmt=fmt), printed.read(b, fmt=fmt)))
    return (f"reading {rd['id']} ({rd['method'].get('reader')}) reads line {r} '{label_of(st['columns'], st['rows'][r], fmt)}' {abs(k)} "
            f"column{'s' if abs(k) > 1 else ''} to the {'right' if k > 0 else 'left'} of the table: one of the two has slid it. Under that "
            f"shift {same} of its {len(pairs)} figures are the same; in place each would be its neighbour's, so they are not doubted one by "
            f"one: look at the print and put the line where it stands")


def _read_blocks(slug: str, page: int, name: str, reader: str | None, box, hint, by: str, adopt: str | None = None, no_tables: bool = False):
    """R56: the page read as blocks with roles, and every figure as its own element (blocks.py), then placed on the scan (lines.py)."""
    import collections
    import time
    from . import blocks, lines
    t0 = time.time()
    got = blocks.read(reader or readers.default_reader("text"), slug, page, box, hint, own=name)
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
        blocks.make_tables(el, reader or readers.default_reader("table"), by, say)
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
            raise DigaError(f"{el.ref}: the base has the printed column{'s' if len(lost) > 1 else ''} {', '.join(lost)}, which this reading does not: not adopted "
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
            raise DigaError("say what the line is: --as entry --level table (dig-a contents -h)")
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
        raise DigaError("give the block: dig-a block SLUG/pN/ELEMENT/bNNN --part t05 | --in \"left column\"; or add one the reading did "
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
                    raise DigaError(f"{other.ref} has no row {', '.join(bad)} (rows: {', '.join(have[:8])}…)")
            what["part"] = str(other.ref)
            what["part_rows"] = prows or None
    if a.into is not None:
        what["path"] = [] if a.into == "-" else [g.strip() for g in a.into.split(">") if g.strip()]
    if a.add:
        if not what.get("part") and not a.text:
            raise DigaError("a block you add is a part of the page (--part NAME[/ROWS]) or text the page prints that nothing holds (--text \"…\" --as ROLE)")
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
        raise DigaError("say what: --part ELEMENT (the table or figure this block is; '-' none) and/or --in \"group > group\" ('-' none), or --box")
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
    b = argforms.box_of(a.box)
    if not (0 <= b[0] < b[2] <= 1000 and 0 <= b[1] < b[3] <= 1000):
        raise DigaError(f"box {b}: x0 y0 x1 y1 in permille of the page, x0 < x1 and y0 < y1")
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
        raise DigaError("name the page: BOOK/pN")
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
        raise DigaError("say what you saw and why it stays: --seen \"what is printed there\" --because \"why the page is right as it is\"")
    if not ref.page:
        raise DigaError("name the place the item names (its `where`): BOOK/pN or BOOK/pN/PART")
    hit = None
    if not ref.element and where == f"{slug}/p{ref.page}":
        from . import coverage as _C
        cov_ = _C.page_cached(slug, ref.page)
        unheld_, _ = _C.answered(slug, cov_)
        u = next((x for x in unheld_ if x.get("key") == a.item), None)
        if u is not None:
            hit = {"where": where, "key": a.item, "what": f"y≈{u['y']}‰ {u['text'][:120]}", "answer_needs": "held-by or not-print"}
    if not hit:
        _, units, _ = H.state(slug)
        for uid, u in units.items():
            if u["unit"].get("kind") == "plan" or ref.page not in set(u["unit"].get("pages") or []):
                continue
            for it in R.checklist(slug, u["unit"], handin=False)["items"]:
                if it["where"] != where:
                    continue
                if it.get("key") == a.item:
                    hit = it
                elif a.item in (it.get("keys") or {}):      # an item listing several facts, each answered on its own (a page's unheld lines)
                    hit = {**it, "what": it["keys"][a.item]}
    if not hit and where == f"{slug}/p{ref.page}" and ref.page in H.left_out_pages(slug):
        from . import coverage as _C
        u = next((x for x in (_C.page_cached(slug, ref.page).get("unheld") or []) if x.get("key") == a.item), None)
        if u is not None:
            hit = {"where": where, "key": a.item, "what": f"y≈{u['y']}‰ {u['text'][:120]} (a page left out)", "answer_needs": "held-by or not-print"}
    if not hit:
        raise DigaError(f"no item {a.item} on {where} asks now (dig-a harness refresh-list {slug} UNIT prints the list; only an item whose "
                         "fix names `dig-a looked` can be answered this way)")
    held_by, not_print = [x.strip() for x in a.held_by or [] if x.strip()], (a.not_print or "").strip()     # one unit per flag: a header cell's id has commas
    garbled = [x.strip() for x in getattr(a, "garbled_of", None) or [] if x.strip()]
    untold = (getattr(a, "untold", None) or "").strip()
    if hit.get("answer_needs"):      # the answer claims a fact dig-a can check: it says which, and what can be checked is
        _looked_claim(slug, ref.page, a.item, held_by, not_print, garbled, untold)
    elif held_by or not_print or garbled or untold:
        raise DigaError(f"{a.item} asks no --held-by or --not-print: answer it with --seen and --because")
    if a.item.startswith("head-row-"):      # R78: "the print repeats the line" is a claim about where the row is printed: checked
        from . import items as _It
        el_ = Element(Ref.parse(where))
        st_ = el_.state()
        on = [(r, p) for r in hit.get("cells") or [] if r in st_["rows"] for p in [_It.head_row_place(el_, st_, r)] if p and p["where"] == "head"]
        if on:
            raise DigaError(f"{a.item}: " + "; ".join(f"{r} is printed at y≈{p['row_y'][0]}-{p['row_y'][1]}‰, {p['why']} (the head's lowest line "
                             f"at y≈{p['head_y'][0]}-{p['head_y'][1]}‰)" for r, p in on) + ". A row that stands on the head is the head typed "
                             "again, not a line the print repeats. Record in the header what the row has and it lacks (a stub column's head: "
                             f"dig-a header {where} …), then drop the row (dig-a drop {where}/ROW --seen … --reason …). If the row's boxes are "
                             f"wrong and the line is printed again lower down, box it there (dig-a pin {where}/ROW/COL --box …) and answer again.")
    looked.add(slug, where, a.item, a.seen, a.because, by, what=hit["what"][:300], held_by=held_by, not_print=not_print, garbled_of=garbled,
               untold=untold)
    say(f"recorded: {where} {a.item} stays ({a.because}); it is asked again only if the fact changes")


def _looked_claim(slug, page, key, held_by, not_print, garbled_of=None, untold=""):
    """A printed line no part holds is answered with a claim dig-a can check: the units that hold it (they must spell it, together), the
    units whose printed line the OCR garbled (they must stand where the line is), or that it is no print. Anything else is refused, with
    the line as the OCR has it and what each named unit says."""
    from . import coverage
    if sum(map(bool, (held_by, not_print, garbled_of, untold))) != 1:
        raise DigaError("say what the line is: --held-by PART/ROW[/COL] (one or more, the units that together spell it; dig-a checks), "
                         "--garbled-of PART/ROW[/COL] (the OCR garbled the printed line these units hold: 'Astios poy' for 'Autres pays'; "
                         "dig-a checks they stand where the line is), or --not-print \"what it is\" (show-through, a stain, an OCR "
                         "invention); only if none is true and you cannot tell from the print, --untold \"what you tried and found\" (a person "
                         "then sees the line with your finding). A unit cut short is completed, not answered.")
    if not_print or untold:
        return
    if garbled_of:          # c005 (TDC): a line the cells hold, read by the OCR as nonsense: checked by place, its likeness said
        r = coverage.page(slug, page)
        u = next((x for x in r.get("unheld") or [] if x.get("key") == key), None)
        if u is None:
            raise DigaError(f"{key}: no such line on pdf {page} now (dig-a coverage {slug}/p{page})")
        got = coverage.garbled(slug, page, u, garbled_of)
        if not got["ok"]:
            hint = coverage.standing_hint(slug, r, u)
            raise DigaError(f"{key}: {got['why']}. Name the units printed on that line (the OCR reads it '{u['text'][:80]}')"
                             + (f"; {hint}" if hint else "; no unit stands there: the record lacks it (extract it, or put its holder's box right: a line of a "
                                                        "table's printed head, its head cell, dig-a pin TABLE/header/COLS --box …)"))
        say(f"{key}: the OCR's '{u['text'][:60]}' stands on the line of {', '.join(garbled_of)} "
            f"('{' '.join(t for _, t in got['units'])[:60]}'); alike {got['like']:.0%}")
        return
    r = coverage.page(slug, page)
    u = next((x for x in r.get("unheld") or [] if x.get("key") == key), None)
    if u is None:
        raise DigaError(f"{key}: no such line on pdf {page} now (dig-a coverage {slug}/p{page})")
    got = coverage.spelled_by(slug, page, u["text"], held_by)
    if got["ok"]:
        twice = coverage.own_printing(slug, r, u, held_by)
        if twice:
            raise DigaError(f"{key}: {coverage.printed_twice_why(twice, u)}")
        if got.get("misread"):          # accepted only through the OCR's known misreadings of figures: said, so the agent sees which
            say(f"{key}: {got['why']}")
        return
    lines = [f"{key}: {got['why']}.", f"  the line as the OCR reads it (y≈{u['y']}‰): {u['text']}"]
    lines += [f"  {uid.split('/', 2)[-1]}: {text[:200]}" for uid, text in got["units"]]
    hint = coverage.standing_hint(slug, r, u)
    lines += ["  Either: complete the unit's text where it is cut short (a correction with --seen what is printed), and the line is held;",
              "  or name the units that do spell it (--held-by, in reading order);",
              "  or, the units standing there hold it and the OCR garbled it, --garbled-of each" + (f" ({hint})" if hint else "") + ";",
              "  or, if the line is no print at all, --not-print \"what it is\"."]
    raise DigaError("\n".join(lines))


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
            raise DigaError(f"{el.ref} is a {el.state()['kind']}, not a figure")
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
        for s_ in printrefs.book_stated(ref.slug):          # R136: said once for the book; asked of no table once the series was looked in
            say(f"{s_['what']}: explained nowhere ({s_['because']}), recorded once for the book at {s_['at']}; looked: {s_['looked'] or '?'}"
                + (f"; the series searched too ({', '.join(s_['books'])})" if s_["books"] else "; the book has no other edition in the library" if s_["series"]
                   else f"; NOT yet looked for in the other editions of its series: dig-a find {ref.slug} \"PATTERN\" --series, then record it again"))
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
                raise DigaError("--withdraw xN --why \"…\"")
            printrefs.withdraw(el, int(str(a.withdraw).lstrip("x")), a.why, by)
            say(f"{el.ref}: reference {a.withdraw} withdrawn (kept in the log)")
            return
        if not a.kind:
            raise DigaError(f"--kind: one of {', '.join(printrefs.KINDS)}")
        t = printrefs.parse_target(el.ref, a.to, a.place, a.external, a.none, a.looked, argforms.box_of(a.box) if a.box else None)
        if a.none in ("not-printed", "not-found"):       # R69: the note may be printed anywhere in the book: say so only of a book searched whole
            have, n, missing = printrefs.searchable(el.ref.slug)
            if a.none == "not-printed" and missing:
                raise DigaError(f"--none not-printed: only {have} of the book's {n} pages can be searched (no word boxes on pdf {printrefs._runs(missing)[:160]}), "
                                 f"so nobody can say the note is printed nowhere. A key of marks is often printed once, in the explanatory notes at the "
                                 f"front or the back: `dig-a find {el.ref.slug} \"PATTERN\" --whole` reads the pages nobody could search with the local OCR "
                                 f"(once, no model tokens) and searches the whole book; found: extract it as a small element on its page and link it (--to pN/ELEMENT). Still not found after that: "
                                 f"--none not-printed. Pages missing from the scan: --none not-found --looked \"which printed pages the scan lacks\"")
            gaps = printrefs.scan_gaps(el.ref.slug)
            if a.none == "not-printed" and gaps:
                raise DigaError("--none not-printed: the scan does not hold the whole book (" + "; ".join(gaps[:3]) + "), and a key of marks is often "
                                 "on such pages (explanatory notes). Say what is true: --none not-found --looked \"searched all scanned pages; the scan "
                                 "lacks printed pages A-B\"")
            t["searched"] = {"pages": have, "of": n}
            if printrefs.book_wide(a.kind, a.mark):         # R136: a key of the book is looked for in its series too, before it is said nowhere
                sr = printrefs.series_search(el.ref.slug)
                if sr is False:
                    from . import series as _series
                    raise DigaError(f"--none {a.none} for the {'way of printing' if a.kind == 'key' else 'symbol'} '{a.mark}': what this book does not "
                                     f"say, the other editions of its series may (R136): {', '.join(_series.members(el.ref.slug))}. Look there "
                                     f"first: dig-a find {el.ref.slug} \"PATTERN\" --series (add --whole for their pages nobody could search yet); "
                                     f"found: --external \"the edition, its page and what it says\" (or --to an element of this book); "
                                     f"not found: this command again, which records which books were searched. A wrong series: dig-a series {el.ref.slug}")
                if sr:
                    t["searched"]["series"] = sr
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
            raise DigaError(f"{ref.slug} has no unit {a.unit}")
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
    from . import guide as G
    G.log("read", ref=getattr(a, "ref", None))
    hint = "\n".join(h for h in ((Path(a.hint_file).read_text(encoding="utf-8").strip() if a.hint_file else None), a.hint, _labels_hint(a.labels_from)) if h) or None
    if getattr(a, "blocks", False):
        ref = Ref.parse(a.ref).need("page")
        el = Element(Ref(ref.slug, ref.page, ref.element or "text"))
        box = _box(a) or (el.reading(el.state()["base"]).get("box") if el.exists() else None)
        if box is None and el.exists() and el.ref.element != "text":
            # dig-a does not guess where a part with no region is printed: the agent says it (--box), or reads the page whole.
            raise DigaError(f"{el.ref} has no region recorded, and dig-a will not guess one. Yours to choose: give the region you see "
                             f"(--box X0 Y0 X1 Y1, permille; dig-a view {ref.slug}/p{ref.page} to look) and it is read there, or read the "
                             f"page whole (dig-a read {ref.slug}/p{ref.page} --as text --blocks) and retire the parts it then holds")
        return _read_blocks(ref.slug, ref.page, el.ref.element, a.reader or readers.default_reader("text"), box, hint, lib.who(a.by), adopt=a.adopt, no_tables=a.no_tables)
    if getattr(a, "contents", False):
        el = Element(Ref.parse(a.ref)).must_exist()
        box = _box(a) or el.reading(el.state()["base"]).get("box")
        return _read_contents(el, a.reader or "vlm", box, hint, lib.who(a.by), adopt=a.adopt)
    el_ = Element(Ref.parse(a.ref))
    r_kind = el_.state().get("kind", "table") if el_.exists() else "table"
    reader = a.reader or readers.default_reader(r_kind)
    answers = (lambda rid: _answers(a, el_, "dig-a reread --adopt", rid)) if a.adopt else None
    if getattr(a, "second", None) and not getattr(a, "bands", None):
        raise DigaError("--second reads in bands: give --bands N too (e.g. --bands 12 --second paddle-vl)")
    if getattr(a, "bands", None):
        return _reread_bands(el_, reader, hint, lib.who(a.by), a.adopt, _box(a), a.bands, a.overlap, trial=a.trial, answers=answers,
                             second=getattr(a, "second", None))
    times = max(1, getattr(a, "times", 1) or 1)
    if times > 1:
        if a.adopt:
            raise DigaError("--times N keeps N readings to compare; adopting is yours once you have seen them (dig-a readings REF, then "
                             "dig-a adopt REF RID --reason …): give --adopt without --times")
        return _reread_times(el_, reader, hint, lib.who(a.by), _box(a), a.number_columns, a.rotate, a.trial, times)
    _reread(el_, reader, hint, lib.who(a.by), a.adopt, _box(a), numbered=a.number_columns, rotate=a.rotate, trial=a.trial, answers=answers)


def _reread_times(el: Element, reader: str, hint, by: str, box, numbered: bool, rotate: float, trial: bool, n: int) -> None:
    """R130: N more readings of an element at once, each kept and compared as a reread is; then the aligned view says where to look."""
    st = el.must_exist().state()
    box = box or el.reading(st["base"]).get("box")
    got = _read_times(reader, el.ref.slug, el.ref.page, st["kind"], box, hint, rotate, n)
    for x in got:
        if isinstance(x, Exception):
            say(f"{el.ref}: one reading failed: {x}")
            continue
        cols, rows, method, notes = x
        if numbered:
            number_columns(cols, rows, method)
        rd = el.add_reading(st["kind"], cols, rows, method, by, box=box, notes=notes)
        _warn_shape(cols, rows, method)
        say(f"{el.ref}: new reading {rd['id']} by {method['reader']} ({method.get('model')}), {len(rows)} rows x {len(cols)} columns")
        _compare(el, rd, by, trial=trial)
    if st["kind"] == "table":
        say(f"next: dig-a readings {el.ref} (every reading aligned to the table, line by line, with the cells they differ on)")


def _reread_bands(el: Element, reader: str, hint, by: str, adopt_reason, box, n: int, overlap: int, trial=False, answers=None,
                  second: str | None = None):
    """R115/R112: the same reader on strips of N printed lines, stitched into one reading kept beside the others (compared as
    any reread; --adopt makes it the base). The strips' boxes, the seams and how alike the shared lines were are in its method.
    R116 `second`: a second reader of another family reads the same strips; both readings are kept and `dig-a agree` says which
    figures they settle (alike, the line confirmed on the page) and which go to the readers on a crop."""
    from . import bands
    st = el.must_exist().state()
    if st["kind"] != "table":
        raise DigaError(f"{el.ref} is not a table: --bands reads tables")
    where = "the region given (--box)"
    if not box:
        box, where = slips.strips_region(el, st)
    names = [c.get("name") or c["id"] for c in st["columns"]]
    rd2 = None
    if second:
        from . import aligned

        def fam_of(r):
            if readers.is_custom(r):
                return aligned.family_of(r)
            got = readers.configured().get(r)
            if got is not None:
                return got.get("family")
            try:
                p = readers.parse_reader(r)
                return readers.family(readers.provider_cfg(f"{p[0]}:{p[1]}" if p and p[1] else (p[0] if p else None))[1]) if p else None
            except DigaError:
                return None
        fam = fam_of(second)
        if fam and fam == fam_of(reader):
            raise DigaError(f"--second {second} is of the same family ({fam}) as {reader}: two readers agree only when independent "
                             "(dig-a readers says each one's family)")
        cols2, rows2, method2, notes2 = bands.read(second, el.ref.slug, el.ref.page, box, names, n, overlap, hint)
        rd2 = el.add_reading("table", cols2, rows2, method2, by, box=box, notes=notes2)
        say(f"{el.ref}: reading {rd2['id']} by {second} ({method2.get('model')}) in {len(method2['bands']['strips'])} strips, "
            f"{len(rows2)} rows x {len(cols2)} columns (the second reader: kept, not compared with the table)")
    cols, rows, method, notes = bands.read(reader, el.ref.slug, el.ref.page, box, names, n, overlap, hint)
    rd = el.add_reading("table", cols, rows, method, by, box=box, notes=notes)
    _warn_shape(cols, rows, method)
    b = method["bands"]
    say(f"{el.ref}: new reading {rd['id']} by {method['reader']} ({method.get('model')}) in {len(b['strips'])} strips of {n} lines over "
        f"{where}, {len(rows)} rows x {len(cols)} columns")
    for s in b["seams"]:
        if s.get("skipped") or not s.get("shared") or s.get("label_conflicts"):
            say(f"  seam before strip {s['strip']}: " + (s.get("skipped") or f"{s.get('shared', 0)} lines shared (of {overlap}), "
                f"{s.get('label_conflicts', 0)} with other labels" + (" — asked again" if s.get("retried") else "")))
    found = slips.find(el, slips.as_table(rd), pdf.page_words(el.ref.slug, el.ref.page), numfmt.of(el.ref.slug, el.ref), box, others=False)
    say(f"  slips in the new reading: {len(found)}" + "".join(f"\n    {slips.text(st, r)}" for r in found))
    if adopt_reason:
        _compare(el, rd, by)            # R115 (judge c355): the differing cells are doubted, as with reread then adopt
        if callable(answers):           # the reading is kept; its adoption names what it answers (R115)
            answers = answers(rd["id"])
        el.adopt(rd["id"], adopt_reason, by, answers=answers)
        say(f"  adopted as the base: now v{el.version()}")
    else:
        _compare(el, rd, by, trial=trial)
    if rd2:
        _agree_report(el, rd["id"], rd2["id"])


def _agree_report(el: Element, ra: str, rb: str, every: bool = False, as_json: bool = False):
    """R116: what two readers of the table settle and what goes on to the readers on a crop (agree.compare). Read-only."""
    from . import agree
    a, b = el.reading(ra), el.reading(rb)
    box = a.get("box") or b.get("box") or slips.table_box(el, el.state())
    words = pdf.page_words(el.ref.slug, el.ref.page)
    got = agree.compare(a, b, words, numfmt.of(el.ref.slug, el.ref), box, ((a.get("method") or {}).get("bands") or {}).get("overlap", 2))
    cells = got["cells"]
    if as_json:
        say(json.dumps({"a": ra, "b": rb, "count": got["count"],
                        "cells": [dict(v, row=r, col=c) for (r, c), v in cells.items()]}, ensure_ascii=False, indent=1))
        return got
    n = len(cells)
    cnt = got["count"]
    say(f"{el.ref}: readers {ra} ({(a.get('method') or {}).get('model')}) and {rb} ({(b.get('method') or {}).get('model')}), "
        f"{n} figures of {ra}'s rows: {cnt.get('settled', 0)} agreed on ({cnt.get('settled', 0) / max(1, n):.0%}: alike, line confirmed, no "
        f"failing sum); to look at: {cnt.get('differ', 0)} differ, {cnt.get('one', 0)} read by one only, {cnt.get('unplaced', 0)} alike "
        f"but the line not confirmed, {cnt.get('sum', 0)} alike in a failing sum")
    nt, na, nb = len(el.state()["rows"]), len(a["rows"]), len(b["rows"])
    if na != nt or nb != nt:
        say(f"  rows: the table {nt}, {ra} {na}, {rb} {nb}: lines a reading lost or added are not in these counts (dig-a slips, the seams above)")
    base = el.state()["base"] == ra
    look = [(k, v) for k, v in cells.items() if v["state"] != "settled"]
    for (r, c), v in (look if every else look[:40]):
        say(f"  {v['state'].upper():8s} {r}/{c}  A {v['a']!r}  B {v['b']!r}  ({v['why']})")
    if len(look) > 40 and not every:
        say(f"  … {len(look) - 40} more (--all)")
    if look:
        said = " ".join(f"{r}/{c}" for (r, c), _v in look[:6])
        say("  next (the order of evidence): the readers on a crop of each, " + (f"dig-a crossread {el.ref}/{said} …" if base else
            f"after adopting {ra} (dig-a adopt {el.ref} {ra} --answers …), dig-a crossread on these cells") +
            "; your eyes only where they still disagree. Agreement says where not to look, never what is printed.")
    return got


def cmd_agree(a):
    """R116: two readers of one table (readings kept: dig-a reread REF --bands 12 --second paddle-vl): which figures they settle
    (alike, and the line confirmed on the page) and which go on to the readers on a crop. Read-only."""
    el = Element(Ref.parse(a.ref).need("page", "element")).must_exist()
    rids = [e["reading"] for e in el.events() if e["event"] == "reading"]
    if not (a.a and a.b):
        raise DigaError("give the two readings: dig-a agree REF RID_A RID_B (the vision model's first; dig-a readings REF lists them)")
    for r in (a.a, a.b):
        if r not in rids:
            raise DigaError(f"{el.ref} has no reading {r}")
    _agree_report(el, a.a, a.b, every=a.all, as_json=a.json)


def _rows_span(st: dict, spec: str) -> list[str]:
    return argforms.expand_rows(spec, list(st["rows"]), one=True)


def cmd_slips(a):
    """R115: slipped lines, found on the page with their evidence (read-only); an agent's diagnosis recorded as fields; the fix
    by moving the reader's figures back as the doubt says."""
    el = Element(Ref.parse(a.ref)).must_exist()
    st = el.state()
    fmt = numfmt.of(el.ref.slug, el.ref)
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
            raise DigaError(f"--cols: {el.ref} has no column {', '.join(bad)}")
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
            (f"dig-a move {el.ref} --answers {iss['id']} --from-col X --to-col Y (or --map; each figure moved recorded), "
             if a.kind in ("misplaced-column", "extra-column", "lost-column", "split-column", "lost", "cut", "merged", "split-line") else "") +
            f"dig-a reread {el.ref} --bands 12 --adopt … --answers {iss['id']}, or dig-a adopt {el.ref} RID --answers {iss['id']}")


def cmd_diagnose(a):
    el = Element(Ref.parse(a.ref)).must_exist()
    return _diagnose(el, el.state(), a, numfmt.of(el.ref.slug, el.ref))


def _slips_move(el: Element, st: dict, iid: str, by: str, crop: str | None = None, relation: str | None = None):
    iss = st["issues"].get(iid)
    if not iss or not iss.get("open") or not str(iss.get("found_by")).endswith(":slip"):
        raise DigaError(f"{el.ref} has no open slip doubt {iid} (dig-a slips {el.ref}; dig-a check raises them as check:slip)")
    det = iss.get("detail") or {}
    if det.get("page"):
        todo = slips.moves(st, det)
    else:           # an agent's diagnosis: each figure of the lines goes `shift` lines on, where the print has it
        if det.get("kind", "shift") != "shift":
            raise DigaError(f"{iid} is a diagnosis of {det.get('kind')} lines: nothing to move; reread the lines (dig-a reread {el.ref} --bands 12 "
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
        raise DigaError(f"{iid}: nothing to move (no line of the run where the page confirms the figure; fix by rereading in bands)")
    # the print is checked before figures move (judge 59b1): a check's doubt needs a crop naming a figure on a line of the run, or a
    # sum that closes only once moved; an agent's diagnosis is checked as any move is (R119: moves.check, shown on more than one
    # line of a long run, no word of the page against it)
    if det.get("page"):
        seen = slips.check_move(el, st, todo, crop, relation)
    else:
        from . import moves
        seen = moves.check(el, st, [{"row": r, "col": c, "now": now, "new": new, "src": (src, c), "reading": None}
                                    for r, c, now, new, src in todo], iss, crop, relation)
    from . import moves as MV
    keys = MV.key_moves(el, st, [{"row": r, "col": c, "now": now, "new": new, "src": (src, c), "part": None, "reading": None}
                                 for r, c, now, new, src in todo], el.keys(st), numfmt.of(el.ref.slug, el.ref))
    for row, col, now, new, src in todo:
        el.correct(row, col, new, by, f"moved from {src} (slip {iid}: the reader put it {det.get('shift', 0):+d} line(s) off)", None,
                   {"basis": "slip", "issue": iid, "kind": "shift", "from": f"{src}/{col}", **seen}, now)
    for (r, c), (key, before, why) in keys["set"].items():
        el._append("key", by, row=r, col=c, key=key, before=before, seen=None, reason=f"{why} (slip {iid})",
                   evidence={"basis": "slip", "issue": iid})
    left = sorted({r for r in det.get("rows", [])} - {t[0] for t in todo})
    if el.state()["issues"].get(iid, {}).get("open"):
        el.resolve(iid, "corrected", by, note=f"moved {len(todo)} figures back" + (f"; lines not confirmed: {', '.join(left[:8])}" if left else ""))
    say(f"{el.ref}: moved {len(todo)} figures as {iid} says (now v{el.version()})")
    for row, col, now, new, src in todo[:20]:
        say(f"  {row}/{col}: '{now}' -> '{new}' (from {src})")
    if keys["said"]:
        say("  footnote keys went with their figures: " + "; ".join(keys["said"][:12]) + (" …" if len(keys["said"]) > 12 else ""))
    for x in keys["left"]:
        say(f"  {x}")
    if left:
        say(f"  lines of the run the page does not confirm, left as they are: {', '.join(left)} — reread them on a crop (dig-a crossread)")


def cmd_move(a):
    """R119: move readers' figures to other cells (another column, another line, a part of a merged cell), each move recorded per
    cell with where it came from, from which reading and the diagnosis it answers (moves.py); `slips --move` is its case for a slip."""
    from . import moves
    el = Element(Ref.parse(a.ref)).must_exist()
    st = el.state()
    iss = st["issues"].get(a.answers)
    if not iss or not slips.fields_of(iss):
        from . import guide as G
        raise DigaError(G.teach(
            "a move answers a diagnosis: what is wrong is recorded as fields dig-a checks before figures move (R115, R119)",
            f"--answers {a.answers}: no doubt with fields of that id on {el.ref}",
            [f"dig-a diagnose {el.ref} --kind misplaced-column|extra-column|shift|… --rows … --cols … --crop \"DPI: rNNN/col=FIG …\"",
             f"then dig-a move {el.ref} --answers iNNN …"]))
    d = iss.get("detail") or {}
    rows = _rows_span(st, a.rows) if a.rows else ([r for r in d.get("rows") or [] if r in st["rows"]] if a.from_col else None)
    todo = moves.plan(el, st, rows, a.from_col, a.to_col, a.shift or 0, a.map, a.reading)
    ev = moves.check(el, st, todo, iss, a.crop, a.sum)
    res = moves.apply(el, st, todo, iss, ev, lib.who(a.by))
    say(f"{el.ref}: moved {res['moved']} figures as {iss['id']} says"
        + (f", {res['left']} cells they left emptied" if res["left"] else "") + f" (now v{el.version()}); shown by "
        + moves.shown(ev))
    for t in todo[:24]:
        say(f"  {t['row']}/{t['col']}: '{t['now']}' -> '{t['new']}'" + (f" (from {t['src'][0]}/{t['src'][1]}"
            + (f" of {t['reading']}" if t.get("reading") else "") + ")" if not t.get("leave") else f" (moved to {', '.join(t['to'])})"))
    if res.get("keys"):
        say("  footnote keys went with their figures: " + "; ".join(res["keys"][:12])
            + (" …" if len(res["keys"]) > 12 else ""))
    for x in res.get("keys_left") or []:
        say(f"  {x}")
    left = moves.not_reached(el, iss)
    if el.state()["issues"].get(iss["id"], {}).get("open"):
        if (d.get("rows") or d.get("cols")) and not any(left.values()):
            el.resolve(iss["id"], "corrected", lib.who(a.by), note=f"moved {res['moved']} figures (dig-a move)")
        elif any(left.values()):
            say(f"  {iss['id']} stays open: "
                + "; ".join(f"its {k} {', '.join(v[:8])}" for k, v in left.items() if v)
                + f" saw no move (move them, reread them, or close it: dig-a confirm … --issue {iss['id']})")


def cmd_import(a):
    by, el = lib.who(a.by), Element(Ref.parse(a.ref))
    notes, extras = {}, {}
    raw = Path(a.csv).read_text(encoding="utf-8-sig")
    if a.kind == "text" and (a.lines or raw.lstrip().split("\n", 1)[0].strip().lower() not in ("text", "line", "lines", "content")):
        # printed text: one line of the file is one row, no header and no '# ' needed (a headerless file; a first line 'text' is a header)
        cols, rows, notes = from_text_lines(raw)
    elif a.lines:
        if not a.columns:
            raise DigaError("--lines needs --columns \"label,col2,col3,…\" (the first is the label column)")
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
                raise DigaError(f"--from {s}: no such element of {el.ref.slug} (the part whose reading this table is taken from)")
            sources.append(sel)
        if sources:
            method["from"] = [str(s.ref) for s in sources]
        nf = T.new_figures(el, cols, rows, seen, sources)
        if nf and not getattr(a, "no_reader", None):
            raise DigaError(
                f"{el.ref}: {len(nf)} figures of this file are on the same line of nothing the readers read (this table's content and "
                "readings, those of the other parts of its page, and of the parts named with --from): "
                + ", ".join(f"{x['row']}/{x['col']} '{x['value']}'" for x in nf[:10]) + (f" … and {len(nf) - 10} more" if len(nf) > 10 else "")
                + ". Figures come from the readers, not from typing (R111); nothing was kept. Rebuilding the table's structure is yours and "
                "passes (a heading, a line of periods moved from the head, a label or key set apart from its figure on its line, a column "
                "put elsewhere, a table split out of the reading of its page or column): only figures no reader read are refused. Figures "
                "a reader read in another cell (a slid line, a merged cell's figures) are moved with dig-a move or dig-a slips --move "
                "(R119), not in a file. Taken from a part on another page: --from "
                "pN/PART. A line or cell the readers missed: read it first on its crop (dig-a reread "
                f"{el.ref} --box X0 Y0 X1 Y1, kept as a reading; dig-a crossread for single cells), then import again. A figure the readers "
                "still disagree on: dig-a fix … --seen \"what is printed\", or `// @COL seen: what is printed` after its line in the file. "
                "A table no reader can read (handwriting, a drawing, a layout every reader fails on after the crops were tried): "
                "--no-reader \"why\", recorded with the reading")
        # R119: figures the readers read, put by the file in other cells than any reader has them (another column, another line, a part
        # of a merged cell): a move, recorded per cell by `dig-a move`, never a whole import. Structure is no move (a column put
        # elsewhere, a label or key set apart from its figure on its line). Refused: a figure taken to another line, and a line whose
        # figures the reader has beside another label (re-paired). A figure put in another column of its line is said, and doubted on
        # its cell when the file is the base (judge 20261123T154207-judge-d77a: same-line moves were a reader's fault in about one case
        # in four; the rest re-alignment, a value across two columns, or nothing moved)
        from . import moves as MV
        mv = [] if MV.exempt() else MV.moved_by_import(el, cols, rows)
        hard = [x for x in mv if MV.refused(x)]
        if hard:
            raise DigaError(MV.refusal(el.ref, hard))
        if mv:
            say(MV.said(el.ref, mv, [c["id"] for c in cols]))
            method["moved"] = [{k: x[k] for k in ("row", "col", "value", "from", "reading", "version", "from_col", "repaired") if x.get(k) is not None}
                               for x in mv]
        if getattr(a, "no_reader", None):
            if not nf:
                raise DigaError("--no-reader says no reader can read this table, but every figure of the file is one the readers read "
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
        except DigaError:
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
            f"by the readers on a crop, {sum(1 for s in stat.values() if s == 'sum')} settled by a sum that closes with the typed figure "
            f"and no other value read, {len(none)} with nothing")
        for x in (d["cells"] if a.all else none):
            say(f"  {T.say(x)}  [{stat[(x['row'], x['col'])]}]")
        if a.crossread or a.flag:
            r = T.catch_up(el, by, use_crossread=a.crossread, flag=a.flag, provider=a.reader)
            for k in ("agree", "look", "flagged"):
                totals[k] += r[k]
            if r.get("sum"):
                say(f"  {r['sum']} settled by a sum that closes with the typed figure and with no other value named (R132: no reader asked, "
                    f"a doubt open on it closed with the relation)")
            if r["crossread"]:
                say(f"  the readers on a crop: {r['agree']} read the typed figure (a note says what they read: no check against the print, R108), "
                    f"{r['look']} do not settle it (a doubt check:typed with what they read and what the sums and the other places of the "
                    f"book say, for your look)")
            elif r["flagged"]:
                say(f"  {r['flagged']} doubts raised (check:typed)")
    say(f"{totals['differ']} typed figures differ from every vision model reading, {totals['nothing']} with nothing recorded"
        + (f"; the readers on a crop: {totals['agree']} agree, {totals['look']} left for a look" if a.crossread else "")
        + (f"; {totals['flagged']} doubts raised" if a.flag and not a.crossread else ""))
    if totals["nothing"] and not (a.crossread or a.flag):
        say("  next: dig-a typed REF --crossread (the readers on a crop of each, R108)")


def cmd_first_look(a):
    """R124: the agent's first look at the places of a table (or of a page's, a book's) that wait for it: figures the OCR reads otherwise,
    doubts raised because two readings differ, sum gaps nothing explains. --list says them and writes nothing."""
    from . import firstlook as FL
    ref = Ref.parse(a.ref)
    els = [Element(ref).must_exist()] if ref.element else [e for e in all_elements(ref.slug) if ref.page is None or e.ref.page == ref.page]
    by = None if a.list else lib.who(a.by)
    if a.in_print:              # judge c948: the agent's own note, after looking at the print
        if not ref.element:
            raise DigaError("--in-print names a doubt of one table: dig-a first-look SLUG/pN/PART --in-print iNNN --seen \"…\"")
        ev = FL.in_print(Element(ref).must_exist(), a.in_print, a.seen or "", by)
        say(f"{ref}: {a.in_print} noted on the print (note n{ev['n']}) and decided: shown \"In the print\", asked of nobody")
        return
    tot = {"places": 0, "sum": 0, "agree": 0, "look": 0, "eye": 0, "unread": 0, "explained": 0}
    for el in els:
        try:
            st = el.state()
        except DigaError:
            continue
        if not st["base"] or st.get("retired") or st["kind"] not in ("table", "text") or not st["rows"]:
            continue
        if a.list:
            ps = FL.places(el, st)
            if ps:
                tot["places"] += len(ps)
                say(f"{el.ref}: {len(ps)} places wait for a first look")
                for p in ps:
                    say(f"  {FL.say_place(p)}")
            continue
        r = FL.run(el, by, provider=a.reader, readers=not a.no_readers)
        if not r["places"] and not r["explained"]:
            continue
        for k in tot:
            tot[k] += r[k]
        say(f"{el.ref}: {r['places']} places: {r['sum']} settled by a sum (restored from evidence), {r['agree']} read alike by both reader "
            f"families on a close crop (recorded, no check against the print), {r['look']} left as doubts with what was tried, {r['eye']} sum "
            f"gaps the readers were asked about before (your eye: --in-print or a decision), {r['unread']} the readers could not be asked")
        for it in r["items"]:
            if it["done"] in ("look", "unread", "eye"):
                say(f"  {it['done']:6} {FL.say_place(it['place'])}" + (f" {it['issue']}" if it.get("issue") and not it['place'].get('issue') else "")
                    + f": {it['said'][:220]}")
    if a.list:
        say(f"{tot['places']} places wait for a first look" + (f"; next: dig-a first-look {a.ref}" if tot["places"] else ""))
        return
    say(f"{tot['places']} places looked at: {tot['sum']} by a sum, {tot['agree']} by the readers, "
        f"{tot['look'] + tot['eye']} left for your eye, {tot['unread']} not read" + (f"; {tot['explained']} sum doubts tried first (R50)" if tot["explained"] else ""))
    if tot["look"]:
        say("  next, on each left: look at the print (dig-a view REF/ROW/COL): as printed, dig-a confirm REF/ROW/COL --issue iNNN --seen \"what is "
            "printed\"; otherwise dig-a fix REF/ROW/COL --to … --expect … --seen \"…\" --reason \"…\"; cannot tell: dig-a decide (a person sees it, "
            "with what was tried)")
    if tot["look"] or tot["eye"]:
        say("  a sum gap: dig-a gives you the gap, its lines, what it tried and what the readers read; what happened is yours to find on the "
            "print, whatever it is: misreads (one or several: dig-a fix each, --seen), a line missing, taken in or counted twice (record the "
            "line, or dig-a decide REF/ROW/COL --issue iNNN --relation \"…\" with what shows it), an error of the print (dig-a first-look "
            "REF --in-print iNNN --seen \"what the print shows\": the note on the print, R83); cannot tell: dig-a decide, and a person sees it")
    if tot["unread"]:
        say("  the places not read still wait: run it again when the readers answer (dig-a readers)")


def cmd_compare(a):
    el = Element(Ref.parse(a.ref)).must_exist()
    rd = el.reading(a.reading)
    say(f"{el.ref}: reading {rd['id']} by {rd['method']['reader']} ({rd['method'].get('model')})")
    _compare(el, rd, lib.who(a.by), a.figures)


def cmd_readers(a):
    def_rd = readers.default_reader("table")
    say(f"default    {def_rd} (first reader for `dig-a read` / `reread` / `stream`; override with DIGA_DEFAULT_READER or --reader)",
        "textlayer  the text embedded in the PDF (free)", "ocr        local OCR for scans: lines of text with positions (CPU)",
        f"vlm        remote vision model: vlm:{readers.default_provider()} (DIGA_VLM_PROVIDER); vlm:NAME[:MODEL] picks another")
    for name in readers.providers():
        _n, c = readers.provider_cfg(name)
        has = readers._key_of(c) is not None
        if c.get("relay"):
            from . import relay
            word = "relay up " if relay.live() else "relay DOWN"
        else:
            word = "available" if has else "no key    "
        say(f"  vlm:{name:10} {word}  {c['api']:9} model {c['model']} (family {readers.family(c) or '?'}) at {c['url']}"
            + (f" — {c['note']}" if c.get("note") else ""))
    for name, c in readers.configured().items():
        gone = readers.missing(c)
        say(f"{name:10} {'not installed here (' + gone + ' is not there)' if gone else 'available'}  {c.get('model', name)} "
            f"(family {c.get('family', '?')})" + (", takes turns on a shared device" if c.get("lock") and not gone else "")
            + (f" — {c['note']}" if c.get("note") and not gone else ""))
    from .models import diga_bridge as _mb
    custom_info = _mb.available_readers()
    for name, info in custom_info.items():
        if info["available"]:
            backend = "llama-server up" if info["server_live"] else info["mode"]
            tag = " [DEFAULT]" if name == def_rd else ""
            status = f"available ({backend}){tag}"
        else:
            status = f"not available ({info['reason']})"
        say(f"{name:16} {status}  {info['model']} (family {info['family']})"
            + (f" — {info['note']}" if info["available"] and info.get("note") else ""))
    say("glyphs     the book's own digits: a reader taught per book by its sums that close (family of its own; CPU). Whether a book "
        "has it and how it read pages held out: dig-a glyphs BOOK (--teach to teach it)")
    fams = {readers.family(readers.provider_cfg(n)[1]) for n in readers.providers() if readers._key_of(readers.provider_cfg(n)[1]) is not None}
    fams |= {c.get("family") for c in readers.configured().values() if not readers.missing(c)}
    fams |= {info["family"] for info in custom_info.values() if info["available"]}
    fams.discard(None)
    if len(fams) < 2:
        say(f"only {len(fams)} model famil{'y' if len(fams) == 1 else 'ies'} can read here ({', '.join(sorted(fams)) or 'none'}): a second, independent reading "
            "needs a key for another provider (docs/readers.md, \"Without a GPU\")")


def cmd_models(a):
    """Manage and continuously improve dig-a's own local neural models (status, check, harvest)."""
    from .models import diga_bridge as _mb, models_dir

    act = a.action
    if act == "status":
        wdir = models_dir()
        ml_py = _mb.resolve_ml_python()
        info = _mb.available_readers()
        def_rd = readers.default_reader("table")
        device_env = (os.environ.get("DIGA_DEVICE") or "auto").strip() or "auto"
        device = _mb.resolve_device()
        server_live = _mb._vlm_server_live()
        server_url = os.environ.get("DIGA_VLM_SERVER") or _mb.DEFAULT_VLM_SERVER_URL
        gpu_bin = _mb.gpu_llama_server_path()
        cpu_bin = _mb.cpu_llama_server_path()
        has_ort = _mb._has_onnxruntime()

        cell_dir = wdir / "diga_cell"
        cell_meta_ok = (cell_dir / "meta.json").is_file()
        cell_fp32 = cell_meta_ok and (cell_dir / "encoder.onnx").is_file() and (cell_dir / "decoder_step.onnx").is_file()
        cell_int8 = cell_meta_ok and (cell_dir / "encoder_int8.onnx").is_file() and (cell_dir / "decoder_step_int8.onnx").is_file()
        cell_onnx_ready = _mb.onnx_cell_available(cell_dir)
        cell_variants = [v for v, ok in (("FP32", cell_fp32), ("INT8", cell_int8)) if ok]
        cell_onnx_status = (
            f"ready ({' + '.join(cell_variants)})" if cell_onnx_ready and cell_variants
            else ("ready" if cell_onnx_ready else "missing")
        )

        rest_dir = wdir / "diga_restore"
        rest_fp32 = (rest_dir / "model.onnx").is_file()
        rest_int8 = (rest_dir / "model_int8.onnx").is_file()
        rest_onnx_ready = _mb.onnx_restore_available(rest_dir)
        rest_variants = [v for v, ok in (("FP32", rest_fp32), ("INT8", rest_int8)) if ok]
        rest_onnx_status = (
            f"ready ({' + '.join(rest_variants)})" if rest_onnx_ready and rest_variants
            else ("ready" if rest_onnx_ready else "missing")
        )

        lay_onnx_path = _mb._onnx_layout_model_path()
        lay_onnx_ready = _mb.onnx_layout_available()
        lay_onnx_status = f"ready ({lay_onnx_path})" if lay_onnx_ready and lay_onnx_path else "missing"

        ml_rt = (
            "in-process torch" if _mb._has_inproc_torch()
            else (str(ml_py) if ml_py else ("onnxruntime CPU" if has_ort else "missing"))
        )
        gpu_bin_s = f"GPU ready ({gpu_bin})" if gpu_bin else "GPU missing"
        cpu_bin_s = f"CPU ready ({cpu_bin})" if cpu_bin else "CPU missing"

        say(f"default reader  : {def_rd}")
        say(f"device          : {device} (DIGA_DEVICE={device_env})")
        say(f"weights dir     : {wdir} ({'exists' if wdir.exists() else 'missing'})")
        say(f"ML runtime      : {ml_rt}")
        say(f"llama-server    : {'up' if server_live else 'down'} ({server_url}; {gpu_bin_s}, {cpu_bin_s})")
        gguf_dir = wdir / "diga_vlm" / "gguf"
        gguf_found = [
            q for q in ("HYBRID_Q4MLP", "Q6_K", "Q4_K_M")
            if (gguf_dir / f"diga-vlm-{q}.gguf").is_file()
        ]
        gguf_status = f"ok ({', '.join(gguf_found)})" if gguf_found else f"missing ({gguf_dir})"
        say(f"  {'DigaVLM GGUF':17s}: {gguf_status}")
        for sub, rel in (("DigaVLM merged", "diga_vlm/merged/config.json"),
                         ("DigaCellNet", "diga_cell/best.pt"), ("DigaRestoreNet", "diga_restore/best.pt")):
            p = wdir / rel
            say(f"  {sub:17s}: {'ok' if p.exists() else 'missing'} ({p})")
        say(f"  {'diga-cell ONNX':17s}: {cell_onnx_status}")
        say(f"  {'diga-restore ONNX':17s}: {rest_onnx_status}")
        say(f"  {'diga-layout ONNX':17s}: {lay_onnx_status}")
        lay_path = _mb.layout_model_path()
        lay_expected = _mb._expected_layout_model_path() or (wdir / "diga_layout" / "best.pt")
        lay_avail = _mb.layout_available()
        lay_size: int | None = None
        if lay_path is not None:
            try:
                lay_size = lay_path.stat().st_size
            except OSError:
                lay_size = None
            size_s = (
                f"{lay_size / (1024 * 1024):.1f} MB" if lay_size is not None and lay_size >= 1024 * 1024
                else f"{lay_size / 1024:.1f} KB" if lay_size is not None and lay_size >= 1024
                else f"{lay_size} B" if lay_size is not None
                else "?"
            )
            lay_state = "active" if lay_avail else "missing runtime"
            say(f"  {'diga-layout':17s}: {lay_state} ({size_s}, {lay_path})")
        else:
            lay_state = "missing"
            say(f"  {'diga-layout':17s}: missing ({lay_expected})")
        # Count sources in library ready for dataset harvesting
        src_root = lib.home() / "sources"
        books = sorted(d.name for d in src_root.iterdir() if d.is_dir()) if src_root.exists() else []
        say(f"library books   : {len(books)} sources under {src_root} (run `dig-a models harvest` to export training data)")
        if getattr(a, "json", False):
            say(json.dumps({
                "default_reader": def_rd,
                "device": device,
                "diga_device_env": device_env,
                "weights_dir": str(wdir),
                "ml_python": str(ml_py) if ml_py else None,
                "onnxruntime": has_ort,
                "llama_server": {
                    "live": bool(server_live),
                    "url": server_url,
                    "gpu_binary": str(gpu_bin) if gpu_bin else None,
                    "cpu_binary": str(cpu_bin) if cpu_bin else None,
                },
                "onnx": {
                    "diga_cell": {
                        "ready": bool(cell_onnx_ready),
                        "variants": cell_variants,
                    },
                    "diga_restore": {
                        "ready": bool(rest_onnx_ready),
                        "variants": rest_variants,
                    },
                    "diga_layout": {
                        "ready": bool(lay_onnx_ready),
                        "path": str(lay_onnx_path) if lay_onnx_path else None,
                    },
                },
                "readers": info,
                "diga_layout": {
                    "available": bool(lay_avail),
                    "status": lay_state,
                    "path": str(lay_path or lay_expected),
                    "size_bytes": lay_size,
                },
                "library_books": books,
            }, indent=2))
        return

    if act == "check":
        if not a.target:
            raise DigaError("`dig-a models check` needs an element REF (SLUG/pN/ELEMENT)")
        ref = Ref.parse(a.target).need("page", "element")
        res = _mb.verify_cells(ref.slug, ref.page, ref.element, dpi=a.dpi, min_flag_conf=a.min_conf)
        if getattr(a, "json", False):
            say(json.dumps(res, indent=2, ensure_ascii=False))
            return
        say(f"{ref}: DigaCellNet verified {res['n_checked']} cells — {res['n_agree']} agree ({res['agreement_rate']*100:.1f}%), "
            f"{res['n_flagged']} flagged (conf >= {a.min_conf:.2f}), {len(res['low_confidence'])} low-confidence")
        for d in res["disagreements"][:25]:
            say(f"  {d['row']}/{d['col']:16s} table={d['table_value']!r:14s} vs diga-cell={d['diga_cell']!r:14s} conf={d['confidence']:.2f}")
        return

    if act == "download":
        from .models import download as _dl

        comps = [c.strip() for c in (getattr(a, "component", None) or []) if c and c.strip()] or None
        try:
            res = _dl.download_models(
                preset=getattr(a, "preset", "cpu") or "cpu",
                repo=getattr(a, "repo", None),
                dest=getattr(a, "dest", None) or getattr(a, "out", None),
                revision=getattr(a, "revision", _dl.DEFAULT_REVISION) or _dl.DEFAULT_REVISION,
                components=comps,
                dry_run=bool(getattr(a, "dry_run", False)),
                force=bool(getattr(a, "force", False)),
                verify=not bool(getattr(a, "no_verify", False)),
                progress=(lambda m: print(m, file=sys.stderr, flush=True)),
            )
        except Exception as exc:
            raise DigaError(f"`dig-a models download` failed: {exc}") from exc
        if getattr(a, "json", False):
            say(json.dumps(res, indent=2, ensure_ascii=False))
            return
        mode_s = "dry-run" if res["dry_run"] else "done"
        say(
            f"models download ({mode_s}): repo={res['repo']} preset={res['preset']} dest={res['dest']} "
            f"downloaded={res['downloaded']} skipped={res['skipped']} bytes={res['total_bytes']}"
        )
        for item in res["files"]:
            say(f"  [{item['status']}] {item['file']}")
        return

    if act == "harvest":
        out_dir = Path(a.out).expanduser() if a.out else (Path(__file__).resolve().parents[2] / "data")
        ml_py = _mb.resolve_ml_python() if not _mb._has_inproc_torch() else Path(sys.executable)
        if ml_py is None:
            raise DigaError("`dig-a models harvest` needs torch/cv2/ML venv (set DIGA_MODELS_PYTHON or .venv-ml)")
        import subprocess
        env = _mb._ml_subprocess_env()
        cmd_argv = [str(ml_py), "-m", "diga.models.dataset", "--lib", str(lib.home()), "--out", str(out_dir),
                    "--only", a.only, "--workers", str(a.workers)]
        say(f"harvesting `{a.only}` training dataset from {lib.home()} -> {out_dir}")
        done = subprocess.run(cmd_argv, env=env)
        if done.returncode != 0:
            raise DigaError(f"dataset harvest exited with code {done.returncode}")
        return


def cmd_glyphs(a):
    """R135: the reader taught by the book's own digits (glyphs.py). BOOK: whether the book has it and how it read pages held out;
    --teach: teach it from the book's closing sums; --sweep: the figures it reads otherwise than the tables hold; a cell: what it
    reads there digit by digit. Evidence only: nothing in a table is changed."""
    import collections
    from . import glyphs as GL
    if isinstance(a.where, list):
        many = _view_refs(argparse.Namespace(ref=a.where, list=None))
        if len(many) > 1:
            if not all(Ref.parse(r).col for r in many):
                raise DigaError(f"glyphs takes several places only as cells ({argforms.FORMS['cells']}): {' '.join(a.where)}")
            rcs = [cmd_glyphs(argparse.Namespace(**{**vars(a), "where": r})) for r in many]
            return max((x for x in rcs if isinstance(x, int)), default=0)
        a.where = many[0]
    ref = Ref.parse(a.where)
    slug = ref.slug
    note = (lambda *x: print(*x, file=sys.stderr)) if a.json else say          # progress never in the JSON
    if a.teach:
        import time as _t
        t0 = _t.time()
        if a.if_due:                    # what dig-a runs itself before a unit, a refresh or a triage starts (runner.execute)
            m = GL.teach_if_due(slug, workers=a.workers, say=note, read=not a.no_read)
            if m is None:
                say(f"{slug}: the book's own digits are taught and nothing is due (dig-a glyphs {slug} says how they read)")
                return 0
        else:
            m = GL.teach(slug, workers=a.workers, say=note)
            if m.get("ok") and not a.no_read:
                n = GL.warm(slug, workers=a.workers, say=note)
                note(f"  {n} tables read with it and kept")
        say(*GL.status_words(slug), f"({_t.time() - t0:.0f} s)")
        return 0 if m.get("ok") else 3
    if ref.row and ref.col:                 # one cell, digit by digit
        el = Element(ref).must_exist()
        st = el.state()
        m = GL.usable(slug)
        if not m:
            say(*GL.status_words(slug))
            return 3
        r = GL.at(el, st, ref.row, ref.col)
        if a.json:
            print(json.dumps(r, ensure_ascii=False, indent=1))
            return
        if not r:
            say(f"{ref}: no figure in that cell")
            return
        say(f"{ref}  table '{r['now']}': {GL.says(r, m)}")
        if r.get("read"):
            rd = r["read"]
            say("  digit by digit (cut " + ("by its pieces" if rd["cut"] == "cc" else "by the page's pitch") + "): "
                + "  ".join(f"[{j}] {d} {w} {c:.2f} (next {x})" for j, (d, w, c, x) in enumerate(zip(rd["digits"], rd["sure"], rd["conf"], rd["runner"]))))
        return
    m = GL.usable(slug)
    if not (a.sweep or ref.page is not None or a.pages):
        say(*GL.status_words(slug))
        return 0 if m else 3
    if not m:
        say(*GL.status_words(slug))
        return 3
    pages = None
    if ref.page is not None:
        pages = {ref.page}
    if a.pages:
        pages = (pages or set()) | set(words.parse_pages(a.pages, lib.source(slug)["pdf_pages"]))
    fs = GL.sweep(slug, pages, leans=a.leans, workers=a.workers, say=note)
    if ref.element:
        fs = [f for f in fs if f["ref"].startswith(f"{ref.slug}/p{ref.page}/{ref.element}/")]
    if a.kind:
        fs = [f for f in fs if f["kind"] in a.kind.split(",")]
    if a.json:
        print(json.dumps(fs, ensure_ascii=False, indent=1))
        return
    n = collections.Counter(f["kind"] for f in fs)
    for k in sorted(n, key=lambda k: GL.KIND_ORDER.get(k, 9)):
        got = [f for f in fs if f["kind"] == k]
        say(f"{len(got)} · {GL.KIND_WORDS[k]}:")
        for f in got[:a.max] if a.max else got:
            say("  " + GL.finding_line(f))
        if a.max and len(got) > a.max:
            say(f"  … and {len(got) - a.max} more (--max 0 for all, --json for all of it)")
    say(f"{len(fs)} figures the book's own digits read otherwise than the table" + (" or lean to another" if a.leans else "")
        + f" ({', '.join(f'{v} {k}' for k, v in n.items()) or 'none'}), the most sure first in each kind. Each is a place to look, "
        "right or wrong on the print: the reader is evidence, never a decision (dig-a glyphs BOOK says how it read pages held out).")




def _vote(el: Element, by: str) -> tuple[int, int, int]:
    """Settle disagreements between readings where a clear majority exists.

    For each cell two readings disagree on, every kept reading is asked. If
    more than half of at least three say the same, that value is taken: the
    doubt is closed if it is already the content, or the cell is corrected,
    marked as decided by vote, with no claim that anyone looked at the page.
    Readings by one model family share their habits, so a vote is weaker than
    a look; it is recorded as what it is."""
    stood = changed = left = 0
    F = numfmt.of(el.ref.slug, el.ref)
    for iss in el.open_issues():
        if not (el.state()["issues"].get(iss["id"]) or {}).get("open"):
            continue      # c007: a correction of the same cell earlier in this loop closed it already
        if not iss["found_by"].startswith("disagreement:") or not iss.get("row") or not iss.get("col"):
            continue
        st = el.state()
        # R130: a count rests only on readings that read the line alone and in place (not merged with a line beside it, its figures
        # not slid: judge bfd5), and never on a table an agent typed (an import is no reading of its own)
        from . import aligned
        al = aligned.align(el, st)
        plain = aligned.plain_readers(al, al["spine"]["rows"].index(iss["row"])) if iss["row"] in st["rows"] else set()
        vals = {k: v for k, v in el.readings_of_cell(iss["row"], iss["col"], st).items()
                if k in plain and (el.reading(k).get("method") or {}).get("reader") not in ("import", "agent", "typed")}
        held = aligned.held_said(al, iss["row"], iss["col"])
        seen = {k: printed.read(v, held.get(k), fmt=F) for k, v in vals.items()}
        current = st["rows"][iss["row"]][iss["col"]]
        cell = (iss["row"], iss["col"])
        now = printed.read(current, el.keys(st).get(cell), fmt=F, looked=cell in (st.get("key_edits") or {}))
        groups: list[list] = []
        for k in vals:
            for g in groups:
                if printed.agree(g[0], seen[k]):
                    g.append(seen[k])
                    break
            else:
                groups.append([seen[k]])
        groups.sort(key=len, reverse=True)
        top = groups[0] if groups else []
        if len(groups) == 1 and len(vals) >= 2:      # the readings only differed in marks, accents or spacing
            el.resolve(iss["id"], "not a difference", by, note="the readings write the same print otherwise: no part of it differs")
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
        models = sorted({x for k in vals if (x := readers.model_of(el.reading(k).get("method")))})
        tally = f"{len(top)} of {len(vals)} readings ({', '.join(f'{k}={v!r}' for k, v in vals.items())})" + (f"; by {', '.join(models)}" if models else "")
        if top[0].text == current or printed.agree(top[0], now):
            el.resolve(iss["id"], "agreed by vote", by, note=tally)
            stood += 1
        else:
            el.correct(iss["row"], iss["col"], top[0].text, by, f"vote: {tally}", None, {"basis": "vote", "readings": vals}, current)
            changed += 1
    return stood, changed, left


def cmd_readings(a):
    """R130: every reading of a table aligned to the table (or to one reading, --against) line by line by content: which lines each has,
    lines only some have, merged or split, lines whose figures slid; per cell what every reading said, with the page's other readings
    on the line and the sums. Read-only: the agent reconciles; nothing here picks a value."""
    from . import aligned
    el = Element(Ref.parse(a.ref).need("page", "element")).must_exist()
    st = el.state()
    if st["kind"] != "table":
        raise DigaError(f"{el.ref} is a {st['kind']}, not a table: its readings are lines of text (dig-a show {el.ref} --reading RID)")
    if a.against and a.against not in aligned.reading_ids(el):
        raise DigaError(f"{el.ref} has no reading {a.against} (dig-a readings {el.ref} lists them)")
    if getattr(a, "settle_strong", False):
        return _settle_strong(el, st, a)
    if getattr(a, "apply", False):
        raise DigaError("--apply goes with --settle-strong (dig-a readings REF --settle-strong lists what it would do first)")
    rows = _rows_span(st, a.rows) if a.rows and not a.against else None
    v = aligned.view(el, st, a.against, rows, every=a.all)
    if a.json:
        say(json.dumps(aligned.as_json(v), ensure_ascii=False, indent=1, default=list))
        return
    if getattr(a, "brief", False):
        aligned.render_brief(v, say, every=a.all)
        return
    aligned.render(v, say)


def _settle_strong(el: Element, st: dict, a) -> None:
    """R131, R132: settle in one call every cell arithmetic settles (aligned.settle_plan), each recorded with its relation: a cell
    holding another value than the one value read a sum closes with is corrected to it (no look claimed: the sum is what it rests
    on); a cell whose value closes a sum no other value named for it closes, whoever gave that value, has its doubts about the figure
    closed; a cell that does not show every digit and whose one closing reading a sum gives is restored from evidence (decided with
    the value to use and the sum as its checked claim; the cell keeps what is printed). Dry run unless --apply."""
    from . import aligned
    plan = aligned.settle_plan(el, st)
    apply = bool(getattr(a, "apply", False))
    by = lib.who(a.by) if apply else None
    acts = {"fix": [], "close": [], "restore": [], "none": [], "skip": []}
    for x in plan:
        acts[x["act"]].append(x)
    say(f"{el.ref}@{st['version']}: {len(plan)} cells where a sum closes with exactly one of the values named for the cell (read, typed, read "
        f"on a crop, named on its doubt), with no other closing it even with other lines as a reading gave them (the kept readings only; "
        f"dig-a reconcile {el.ref} counts the OCR, the text layer and the book's own digits too, each a family of its own)")
    done = {"fix": 0, "close": 0, "restore": 0}
    for x in acts["fix"] + acts["close"] + acts["restore"]:
        cell = f"{x['row']}/{x['col']}"
        head = (f"  {cell:18s} {x['now'] or '(blank)'} -> {x['value']} (read so by {x['read']})" if x["act"] == "fix"
                else f"  {cell:18s} {x['now']} keeps what is printed; to use {x['value']}, restored from evidence" + (f" ({', '.join(x['doubts'])})" if x["doubts"] else "")
                if x["act"] == "restore" else f"  {cell:18s} {x['now']} stands; closes {', '.join(x['doubts'])}")
        say(f"{head}   [{x['relation']}]")
        if not apply:
            continue
        try:
            _settle_one(el, x, by)
            done[x["act"]] += 1
        except DigaError as e:
            say(f"    not done: {e}")
    for x in acts["skip"]:
        say(f"  {x['row'] + '/' + x['col']:18s} {x['now']} (the sum says {x['value']}): left, {x['why']}")
    say(f"{len(acts['fix'])} to correct, {len(acts['close'])} whose value stands with open doubts to close, {len(acts['restore'])} held "
        f"whose value to use a sum gives, {len(acts['none'])} already settled with nothing open, {len(acts['skip'])} left for you")
    if apply:
        say(f"done: {done['fix']} corrected, {done['close']} settled, {done['restore']} restored from evidence (now v{el.version()}); "
            f"next: dig-a check {el.ref} (the sums those corrections close)")
    elif acts["fix"] or acts["close"] or acts["restore"]:
        if acts["fix"]:
            say("  a sum gives the true total, not always what is printed: a misprinted figure a reader set right closes it too (TDC p20 "
                "r042/1871 prints 186 where 181 + 7 = 188, and two readings gave 188). Where you know the print keeps a figure, record it "
                "first (confirm --outcome 'misprint kept', or decide --use): it is then left alone")
        say(f"dry run: nothing written. To do it: dig-a readings {el.ref} --settle-strong --apply --by NAME")


def no_look(x: dict) -> dict:
    """What a correction made with no look rests on, kept on the correction: the families of readers that read the value and the sum
    that closes only with it. Never a `seen`."""
    return {"basis": "reconciled", "families": list(x.get("families") or []), "read": dict(x.get("by_family") or {}),
            "relation": x["relation"], "looked": False}


def _settle_one(el: Element, x: dict, by: str) -> None:
    """One cell of aligned.settle_plan done: a fix recorded as reconciled (no look), a restoration from evidence, or doubts closed."""
    evid = ["row-identity"] if str(x.get("sum") or "").endswith(f" on {x['row']}") else ["column-sum"]     # a sum across its line, or down the lines
    now = el.state()
    if x["act"] == "fix":
        fact = facts.build(el, now, x["row"], x["col"], "corrected", x["value"], {"relation": [x["relation"]]},
                           overrides={(x["row"], x["col"]): x["value"]})
        el.correct(x["row"], x["col"], x["value"], by, f"R131 arithmetic, no look: {x['why']}"[:400], None, no_look(x), x["now"], fact=fact)
        _say_resting(el, x["row"])
    elif x["act"] == "restore":
        _restore_by_sum(el, now, x, by, evid)
    else:
        fact = facts.build(el, now, x["row"], x["col"], "kept", x["now"], {"relation": [x["relation"]]})
        for iid in x["doubts"]:
            if (now["issues"].get(iid) or {}).get("open"):
                el.resolve(iid, "closes now", by, note=f"R132 arithmetic: {x['why']}"[:400], evidence=evid, fact=fact)


def cmd_reconcile(a):
    """The reconstruction that best explains every reading of a table and its sums, proposed cell by cell with what supports each
    and what speaks against it, plainly supported first; --accept takes the ones the agent judges right, each recorded as reconciled
    with a claim dig-a checks. Decides nothing by itself."""
    from . import guide, reconcile
    ref = Ref.parse(a.ref)
    if getattr(a, "measure", False):
        if ref.page or ref.element:
            raise DigaError("--measure is the book's: dig-a reconcile SLUG --measure")
        M = reconcile.measure_book(ref.slug, say)
        return _say_measure(ref.slug, M)
    if getattr(a, "apply", False) or getattr(a, "leave", None):
        raise DigaError(f"reconcile no longer applies anything itself: it proposes, you accept. dig-a reconcile {a.ref} lists the "
                         f"proposals with what supports and what speaks against each; then dig-a reconcile {a.ref} --accept plain (every "
                         "plainly supported one) or --accept ROW/COL,… (--because \"…\" for a contested one); a cell you know otherwise "
                         "you simply do not accept")
    el = Element(ref.need("page", "element")).must_exist()
    st = el.state()
    if st["kind"] != "table" or not st.get("rows"):
        raise DigaError(f"{el.ref} is not a table with lines: there is nothing to reconcile (dig-a read {el.ref} first)")
    if a.accept:
        done, P = reconcile.accept(el, a.accept, lib.who(a.by), a.because)
        for x in done:
            say(f"  {x['row'] + '/' + x['col']:18s} {x['now'] or '(blank)'} -> {x['value']}" if "act" not in x else
                f"  {x['row'] + '/' + x['col']:18s} {x['now']} " + ("stands" if x["act"] == "close" else f"to use {x['value']}"))
        for x, why in P.get("skipped") or []:
            say(f"  {x['row'] + '/' + x['col']:18s} not taken: {why}")
        guide.log("reconcile", ref=str(el.ref))
        aligned_clear()
        again = [x for x in reconcile.plan(el)["proposals"] if x["grade"] == "plain"]
        say(f"accepted {len(done)} (now v{el.version()}): each correction recorded as reconciled, not looked at, with who read it and "
            "the sum; its claim is checked again at hand-in." + (f" {len(again)} plainly supported proposals now: dig-a reconcile "
                                                                 f"{el.ref} lists them" if again else "") + f" next: dig-a check {el.ref}")
        return
    P = reconcile.plan(el, st)
    fams, props, M = P["families"], P["proposals"], P["measure"]
    say(f"{el.ref}@{st['version']}: sources by family (a family is one witness however often it read): "
        + "; ".join(f"{f}: {n} {'readings' if f == aligned_vision() else 'values at cells'}" for f, n in fams.items() if n))
    by = {g: [x for x in props if x["grade"] == g] for g in reconcile.GRADES}
    say(f"proposals: {len(props)} cells where the reading that explains the readings and the sums best differs from the table; nothing "
        "is written" + (f". The book's record: {reconcile.audit_words(reconcile.audit(el.ref.slug))}" if props else ""))
    heads = {"plain": "plainly supported (read so at the cell, a sum closes only with it, nothing against)",
             "contested": "contested (yours to weigh: accept with --because, a reader on a crop, or a look)",
             "known": "the print is known here (a look, a person, a misprint kept): a new look decides, not a proposal"}
    for g in reconcile.GRADES:
        if not by[g]:
            continue
        say(f" {heads[g]}: {len(by[g])}")
        for x in by[g][:40 if a.all else 25]:
            say(f"  {x['row'] + '/' + x['col']:18s} {x['now'] or '(blank)'} -> {x['value']}   for: {'; '.join(x['for'])}")
            for w in ([x["known"]] if x["known"] else []) + x["against"]:
                say(f"  {'':18s}   against: {w}")
            for f in x["shared"]:
                say(f"  {'':18s}   measured: {reconcile.shared_words(M, f, x['kind'])}")
        if len(by[g]) > (40 if a.all else 25):
            say(f"  … {len(by[g]) - (40 if a.all else 25)} more")
    if P["stands"]:
        say(f" {len(P['stands'])} cells whose value stands, or whose held digit a sum gives (no figure changes): accepted with the plain ones")
    left = P["open"]
    say(f"the short list, {len(left)} cells: a value read closes a failing sum with another cell's, or nothing settles it alone "
        f"(the readers on a crop: dig-a crossread; your eye where something seems off)")
    for (r, c), why in list(left.items())[:25]:
        say(f"  {r + '/' + c:18s} {why[0][:160]}")
    if len(left) > 25:
        say(f"  … {len(left) - 25} more")
    if P["blocks"]:
        say(f"{len(P['blocks'])} failing sums no value read closes (a misread no reader saw, a slipped line, or a misprint)")
        for s_ in P["blocks"][:8]:
            tot = next((k for k, f_ in s_["cells"] if f_ > 0), s_["cells"][0][0])
            say(f"  {tot[0] + '/' + tot[1]:18s} off by {s_['gap']:,.0f} over {len(s_['cells']) - 1} lines")
    if P.get("weak"):
        say(f"{len(P['weak'])} more failing sums dig-a does not hold the print to, too few of their kind closing here (many misreads, or a "
            "print that does not add): they settle nothing")
    if P["differs"]:
        say(f"{len(P['differs'])} cells another family reads otherwise that no sum settles (information: "
            + ("listed below" if a.all else "--all lists them") + ")")
        for (r, c), why in (P["differs"].items() if a.all else []):
            say(f"  {r + '/' + c:18s} {why[:160]}")
    if (sx := P.get("strips")):
        say(f"open: {sx['open']} of {sx['figures']} figures ({sx['open'] / sx['figures']:.0%}, above {sx['share']:.0%}): "
            + (f"a strip reading is kept already ({sx['kept']}): what is left is for the crop and the eye" if sx["kept"] else
               f"one strip reading may settle many at once: {sx['command']} (cut otherwise than a whole reading, it misreads "
               f"otherwise; the readings you have, {fams.get(aligned_vision(), 0)} of one model, are one witness however many agree). "
               "Then reconcile again. Yours to decide"))
    guide.log("reconcile", ref=str(el.ref))
    if by["plain"] or by["contested"] or P["stands"]:
        say(f"to take them: dig-a reconcile {el.ref} --accept plain (every plainly supported one), or --accept ROW/COL,… (--because \"…\" "
            "for a contested one). A misprint you know: record it first (confirm --outcome 'misprint kept'): it then speaks against")


def _say_measure(slug: str, M: dict) -> None:
    from . import reconcile
    fams = sorted({k[0] for k in M["stats"] if len(k) == 2 and k[1] is None})
    say(f"{slug}: shared misreads measured on the settled cells of {M['tables']} tables (a look, a person or a sum settled them; where "
        "the vision model and another family read alike and another reader read otherwise)")
    for f in fams:
        say(f"  {reconcile.shared_words(M, f, None)}")
        kinds = sorted((k[1] for k in M["stats"] if len(k) == 2 and k[0] == f and k[1]), key=lambda k: -M["stats"][(f, k)])
        for k in kinds[:8]:
            say(f"    reading {k[0]} where another read {k[1]}: wrong in {M['stats'][(f, k, 'wrong')]} of {M['stats'][(f, k)]}")


def aligned_clear() -> None:
    from . import aligned
    aligned._CELLS.clear()


def aligned_vision() -> str:
    from .aligned import VISION
    return VISION


def _restore_by_sum(el: Element, st: dict, x: dict, by: str, evid: list) -> None:
    """One held cell restored from evidence by the bulk settle (R132): its open doubts about the figure decided with the value the
    sum gives and the sum as the checked claim (R82); with none open, the cell's own doubt is raised by the decision, as `decide
    --settled-by` raises it. What the print showed (the reasons and what was seen of the cell's last doubt) is kept on it."""
    from . import settles
    r, c, val = x["row"], x["col"], x["value"]
    claims = [settles.check(el, st, r, c, val, cl) for cl in x["claims"]]          # each checked again here; nothing written before all hold
    mine = [i for i in el.open_issues(r, c) if i.get("col") == c]
    past = [i for i in st["issues"].values() if i.get("row") == r and i.get("col") == c]
    why = list(dict.fromkeys(w for i in (mine or past[-1:]) for w in i.get("why") or [] if w != "other")) or None
    seen = next((str(sx["seen"]) for i in reversed(past) for sx in reversed(i.get("settlements") or []) if sx.get("seen")), None)
    if not mine:
        _can_raise_for_claims(el, r, c)
        mine = [_raise_for_claims(el, r, c, claims, by, why, evid, None)]
    fact = facts.build(el, el.state(), r, c, "settled", val, None, claims=claims, uses=True)
    said = f"the sum gives {val} for what the print does not show" + (f" (seen: {seen})" if seen else "")
    for i in mine:
        el.decide(i["id"], said[:400], by, val, why=why, evidence=evid, settles=claims, fact=fact)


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
    """Retired (R130). It read a page until two readings agreed on the table's shape, built the table on one of them, compared only
    the readings of that shape and let a majority change cells: a reading with a line more or less had no say, and a count chose
    the table. Readings are now the agent's: as many as it wants, then all of them aligned, and the agent reconciles."""
    raise DigaError(
        "dig-a batch is retired (R130: it kept only readings of one shape and let a count choose the table). Read each page yourself, "
        "as many times as you want, pages side by side: `dig-a read SLUG/pN --as NAME --times 3 --hint-file F` (the readings run at once; "
        "several pages: one such command each, in the background, then wait), more later with `dig-a reread REF --times N`, strips "
        "with `reread --bands`. Then `dig-a readings REF`: every reading aligned to the table line by line (structure first: lines only "
        "some readings have, merged, split, slid), each cell with what every reading said, the page's other readings and the sums. "
        "You reconcile: adopt the reading you choose (dig-a adopt REF RID --reason …), fix the structure, settle the figures that differ.")


def _iter_read_times(reader: str, slug: str, page: int, kind: str, box, hint, rotate: float, n: int):
    """Yield `n` concurrent readings as each completes so earlier completed reads persist if a later read times out."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    def one(_):
        err = None
        for _try in range(3):
            try:
                return readers.read(reader, slug, page, kind, box, hint, rotate=rotate)
            except DigaError as e:
                err = e
        return err
    with ThreadPoolExecutor(max(1, min(n, 8))) as pool:
        futs = [pool.submit(one, i) for i in range(n)]
        for f in as_completed(futs):
            yield f.result()


def _read_times(reader: str, slug: str, page: int, kind: str, box, hint, rotate: float, n: int) -> list:
    """`n` readings of one region at once (the gateway's own limits pace them, lib.slots), each asked again up to twice when its
    answer cannot be parsed. Returns [(cols, rows, method, notes) or the error], in the order asked."""
    return list(_iter_read_times(reader, slug, page, kind, box, hint, rotate, n))


def _remind_to_measure(slug, by=None):
    """Every run ends by saying what earlier runs measured and what experiments are open, so the
    next choice is made from evidence and an open question is not forgotten. The figures are those of
    the pages this agent read first (`by`); with none settled yet, the source's own, said to be everyone's."""
    if os.environ.get("DIGA_NO_REMIND", "").strip().lower() in ("1", "true", "yes") or str(by or "").startswith("dig-a unit prep"):
        return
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
        open_ones = [k for k, v in tomllib.loads(exp.read_text(encoding="utf-8")).items()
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
        d = differences(st, el.reading(rid), numfmt.of(el.ref.slug, el.ref), el.keys(st), set(st.get("key_edits") or {}))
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
            raise DigaError(f"the latest reading {a.reading} is not newer than the current base {base['id']}: nothing to adopt (import first, then adopt latest)")
    old = el.reading(el.state()["base"])["method"].get("footnote_keys_moved_out") or {}
    new_keys = el.reading(a.reading)["method"].get("footnote_keys_moved_out") or {}
    if old and not new_keys:
        say(f"warning: the current base set aside {sum(len(v) for v in old.values())} footnote keys and {a.reading} holds none; "
            f"they stay in the old reading only. Record them as cell notes (dig-a note) or keep them in the cells of your CSV.")
    carry = True if a.carry else (False if a.fresh else None)
    answers = _answers(a, el, "dig-a adopt", a.reading)
    st_before = el.state()
    ev = el.adopt(a.reading, a.reason, lib.who(a.by), carry, answers=answers)
    _adopt_hint(el, st_before, a.reading)
    try:        # the page's reading now stands: the tables it sees that no part holds become parts
        from . import blocks as _Bk
        if _Bk.is_blocks_reading(el.reading(a.reading)) and not getattr(a, "no_tables", False):
            _Bk.make_tables(el, el.reading(a.reading)["method"].get("reader_spec") or readers.default_reader("table"), lib.who(a.by), say)
            _say_build_asks(el)
    except DigaError:
        raise
    except Exception as e:          # noqa: BLE001
        say(f"  (tables the reading sees were not made parts: {e})")
    say(f"{el.ref}: reading {a.reading} is now the base (v{el.version()}); " + (
        "earlier corrections were carried over" if ev.get("carry", True) else
        "earlier corrections were NOT carried (the new table starts from its own figures; --carry to carry them)"))
    _say_kept_structure(el, ev)
    _typed_doubts(el, lib.who(a.by))


def _say_kept_structure(el: Element, ev: dict) -> None:
    """c048: what a fresh adopt did with the spans and roles recorded on the old base, said (a drop used to be silent: TDC pdf 42
    lost its 17 braces to a second import and its labels were boxed over the country column)."""
    kept, dropped = ev.get("kept_structure") or {}, ev.get("dropped_structure") or []
    if kept:
        say(f"  printed structure recorded before kept, as it still fits the new table: {len(kept.get('spans') or [])} spans, "
            f"{len(kept.get('roles') or [])} line roles (dig-a show {el.ref} --lines shows them; dig-a span REF/rN … --clear or dig-a role REF/rN --as - drops one)")
        named = [f"the span on {x['row']} over {', '.join(x['cols'])}" + (f" down to {x['down'][-1]}" if x.get("down") else "") for x in kept.get("spans") or []]
        named += [f"the role {x['role']} of {x['row']}" for x in kept.get("roles") or []]
        for d in named[:24]:                     # each one named, as the dropped ones are: the agent checks them on the print (judge 9eca)
            say(f"    {d}")
        if len(named) > 24:
            say(f"    … {len(named) - 24} more (in the adopt event's kept_structure)")
    if dropped:
        say(f"  printed structure recorded before that no longer fits the new table, dropped ({len(dropped)}): record again what still "
            f"holds on the print (dig-a span, dig-a role, or the {{down=N}} and {{role}} marks of import --lines):")
        for d in dropped[:12]:
            say(f"    {d}")
        if len(dropped) > 12:
            say(f"    … {len(dropped) - 12} more (in the adopt event's dropped_structure)")


def _adopt_hint(el: Element, before: dict, rid: str) -> None:
    """R121: a reading taken as the table moments after it was made, changing figures: name them and say readers first. (The audit:
    94 imports adopted within ten seconds of being made, the figures they changed never looked at again.)"""
    from . import guide as G
    from .element import differences
    if not G.in_run():
        return
    try:
        rd = el.reading(rid)
        made = datetime.datetime.fromisoformat(str(rd.get("made")).replace("Z", "+00:00"))
        age = (datetime.datetime.now(datetime.timezone.utc) - made).total_seconds()
        d = differences(el.state(), {"columns": before["columns"], "rows": [{"id": r, "cells": c} for r, c in before["rows"].items()]})
    except Exception:          # noqa: BLE001  (nothing to compare: say nothing)
        return
    figs = [x for x in d["diffs"] if re.search(r"\d", str(x.get("current") or "")) and re.search(r"\d", str(x.get("other") or ""))]
    if not figs or age > 300:
        return
    xr = {e.get("cell") for e in G.entries("crossread")}
    todo = [f"{el.ref}/{x['row']}/{x['col']}" for x in figs if f"{el.ref}/{x['row']}/{x['col']}" not in xr]
    if not todo:
        return
    say(f"[dig-a: this table was made {age:.0f} s ago and changes {len(figs)} figure{'s' if len(figs) != 1 else ''} of the table it "
        f"replaced; {len(todo)} were not crossread in this run. Where two readings differ, neither is the print: before relying on "
        f"them, `dig-a crossread {' '.join(todo[:12])}{' …' if len(todo) > 12 else ''}` (or `dig-a crossread {el.ref} --open`).]")


def _typed_doubts(el: Element, by: str) -> None:
    """R111: a typed base's figures that differ from every vision model reading say what is printed (the file's `// @COL seen: …`),
    else get a doubt `check:typed` for the readers on a crop and then the agent's eye."""
    from . import moves as MV
    from . import typed as T
    st = el.state()
    rd = el.reading(st["base"]) if st["base"] else None
    if st["kind"] == "table" and rd:
        MV.raise_doubts(el, by, out=say)        # R119: figures the import put in another column of their line
    if st["kind"] != "table" or not rd or rd["method"].get("reader") not in T.TYPED:
        return
    seen = {tuple(k.split("/", 1)): v for k, v in (rd["method"].get("seen") or {}).items()}
    T.raise_doubts(el, by, seen, out=say)


# ---- looking -----------------------------------------------------------------

def _rows_wanted(st: dict, rows: str | None, match: str | None) -> set | None:
    """`show --rows r010-r020,r031` and `--match REGEX` (any cell of the line): the lines asked for, or None for all (item 6 of the
    project step 2026-11-27: units piped a whole table through grep/head/sed about 100 times in 388 shows on fao-crops-1953)."""
    if not rows and not match:
        return None
    ids = list(st["rows"])
    out = set(ids)
    if rows:
        got = set(argforms.expand_rows(rows, ids))
        out &= got
    if match:
        rx = re.compile(match, re.I)
        out &= {r for r, cells in st["rows"].items() if any(rx.search(str(v or "")) for v in cells.values())}
    return out


def _show(el: Element, version, as_csv: bool, row: str | None = None, a_keys_hidden: bool = False, wide: bool = False,
          only: set | None = None):
    st = el.must_exist().state(version)
    if only is not None:
        if not only:
            say(f"# {el.ref}: no line is asked for (--rows / --match)")
            return
    if as_csv:
        sys.stdout.write(to_csv(st))
        return
    from .element import with_restored
    restored = with_restored(st, el)["restored"]          # R82, R92, R122: a cell restored (by checked evidence or a person's reading)
    asks = lambda i: i["open"] and (i.get("row"), i.get("col")) not in restored         # is asked of nobody: its doubts are not open questions
    open_cells = {(i.get("row"), i.get("col")) for i in st["issues"].values() if asks(i)}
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
    body = [[r] + [mark(r, c) for c in cols] for r in st["rows"] if row in (None, r) and (only is None or r in only)]
    if st["kind"] != "text" and structure.has_structure(st) and row is None and only is None:
        # the printed form: header lines with their spans, roles, full-width labels, a spanned value once across its columns
        for line in structure.render(st, {b[0]: dict(zip(cols, b[1:])) for b in body}, wide):
            say(line)
        say(f"# printed structure: {len(st['header'])} header cells, {len(st['roles'])} recorded roles, "
            f"{sum(len(v) for v in st['spans'].values())} spans (dig-a structure {el.ref}); a value centred across columns is ONE printed value")
        hs = structure.holds(st)
        if hs:
            say(f"# {len(hs)} figures printed once for several lines, held where they are stored (no figure of that line's own): "
                + "; ".join(f"{h['row']}/{h['col']} for {structure._ranges(h['rows'], st)}" for h in hs[:6]) + (" …" if len(hs) > 6 else ""))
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
    n_open = sum(1 for i in st["issues"].values() if asks(i))
    if st["corrected"] or n_open or restored:
        say(f"# * corrected ({len(st['corrected'])})   ? open issue ({n_open}; dig-a issues {el.ref.slug})"
            + (f"   restored ({len(restored)}: " + ", ".join(f"{r}/{c} {x['use']}" + (" not told on this copy, a person looked"
                                                                                       if any(s.get("untold") and s.get("kind") == "person" for s in x["settles"])
                                                                                       else " by checked evidence and a person's reading"
                                                                                       if {s.get("kind") == "person" for s in x["settles"]} == {True, False}
                                                                                       else " by a person's reading" if any(s.get("kind") == "person" for s in x["settles"]) else "")
                                                         for (r, c), x in list(restored.items())[:6]) + (" …" if len(restored) > 6 else "") + ")" if restored else ""))
    lows = [i for i in st["issues"].values() if i["open"] and is_low(i)]
    if lows:          # R123.4: a reviewer answered but was not sure: the doubt stays open, their value a candidate
        say(f"# low confidence ({len(lows)}: " + ", ".join(f"{i.get('row')}/{i.get('col')} {i.get('use') or (i.get('detail') or {}).get('candidate') or ''}".rstrip()
                                                          + f" by {reviewer_words(i.get('decided_by') or i.get('by'))}" for i in lows[:6])
            + (" …" if len(lows) > 6 else "") + "): a reviewer's answer they were not sure of, a candidate, not evidence; the doubt stays open")
    if set_aside:
        say(f"# [k)] after a figure: a footnote key printed beside it, set aside from the cell by the reading {rd['id']} "
            f"({len(set_aside)}; keyed by the reading's rows, so check them after rows were moved)")
    if rd.get("notes"):
        say(f"# reader's notes: {rd['notes']}")


def _show_reading(el: Element, rid: str, wide: bool = False, form: str | None = None):
    """`show REF --reading ID`: one kept reading of the element as it was read (not the settled content), to compare readings before
    adopting one (the hint after a blocks read). A blocks reading: each block with its role, and the part of the page it is (c247)."""
    from .blocks import is_blocks_reading, build_line
    el.must_exist()
    st = el.state()
    known = [e["reading"] for e in el.events() if e["event"] == "reading"]
    if rid not in known:
        raise DigaError(f"{el.ref} has no reading '{rid}' (its readings: {', '.join(dict.fromkeys(known)) or 'none'}; dig-a readings {el.ref})")
    rd = el.reading(rid)
    retired = el.retired_readings()
    tag = "the base" if rid == st["base"] else (f"retired: {retired[rid]}" if rid in retired else "kept beside the base " + str(st["base"]))
    m = rd.get("method") or {}
    say(f"# {el.ref} reading {rid} ({tag})  read by {m.get('reader')}{'/' + m['model'] if m.get('model') else ''}"
        f"{', made ' + str(rd['made']) if rd.get('made') else ''}: {len(rd.get('rows') or [])} rows x {len(rd.get('columns') or [])} columns")
    cols = [c["id"] for c in rd.get("columns") or []]
    rows = rd.get("rows") or []
    if form and not is_blocks_reading(rd):
        apart = m.get("footnote_keys_moved_out") or {}
        if form == "csv":
            import csv as _csv
            w = _csv.writer(sys.stdout)
            w.writerow(["row"] + cols)
            for r in rows:
                w.writerow([r.get("id")] + [(r.get("cells") or {}).get(c) or "" for c in cols])
            return
        from . import marks as MK
        print(f"columns: {','.join(cols)}   (reading {rid} as it was read; import with: dig-a import {el.ref} FILE --lines "
              f"--columns \"{','.join(cols)}\" --method …)", file=sys.stderr)
        for r in rows:
            vals = [MK.for_lines(str((r.get("cells") or {}).get(c) or ""), (apart.get(r.get("id")) or {}).get(c)).replace("\n", "\\n")
                    for c in cols]
            say(" | ".join([vals[0] if vals else ""] + [v or "_" for v in vals[1:]]))
        return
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
        # c048: the keys the reading set aside beside its figures are part of what it read: shown as in show --lines, `figure[key]`
        apart = m.get("footnote_keys_moved_out") or {}

        def cell(r, c):
            v = str((r.get("cells") or {}).get(c) or "")
            k = (apart.get(r.get("id")) or {}).get(c)
            return f"{v or '_'}[{k}]" if k else v
        grid = [["row"] + cols] + [[str(r.get("id"))] + [cell(r, c) for c in cols] for r in rows]
        widths = [min(cut, max(len(g[i]) for g in grid)) for i in range(len(cols) + 1)]
        for g in grid:
            say("  ".join(v[:cut].ljust(w) if i < 2 else v[:cut].rjust(w) for i, (v, w) in enumerate(zip(g, widths))).rstrip())
    if rd.get("notes"):
        say(f"# reader's notes: {rd['notes']}")
    if not is_blocks_reading(rd) and (m.get("footnote_keys_moved_out") or {}):
        say("# figure[key]: a footnote key this reading set aside beside the figure (_[key]: beside an empty cell)")
    if rid != st["base"]:
        say(f"# adopt it: dig-a adopt {el.ref} {rid} --reason …; row by row against the content: dig-a readings {el.ref}")


def cmd_show(a):
    ref = Ref.parse(a.ref)
    if getattr(a, "reading", None):
        return _show_reading(Element(ref).must_exist(), a.reading, a.wide, "lines" if a.lines else "csv" if a.csv else None)
    if a.lines:         # the content in the `import --lines` format, to edit and import instead of typing a table again
        from . import marks as MK
        if getattr(a, "rows", None) or getattr(a, "match", None):
            raise DigaError(f"--lines prints the whole table, a file to edit and import whole (a file of some lines imported would "
                             f"drop the others); some lines as shown: dig-a show {ref} --rows … / --match …, without --lines")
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
        order = list(st["rows"])
        pre: dict = {}
        on_span: dict = {}
        for g in sorted(st["gathers"].values(), key=lambda g: -len(g["rows"])):
            rows = [r for r in g["rows"] if r in st["rows"]]
            if len(rows) < 2 or rows != order[order.index(rows[0]):order.index(rows[0]) + len(rows)]:
                continue
            sp = next((x for x in st["spans"].get(rows[0], []) if [rows[0]] + list(x.get("down") or []) == rows), None)
            if not g.get("label") and sp is not None:
                on_span[(rows[0], sp["cols"][0])] = g.get("marks")
                continue
            lab = g.get("label") or {}
            col = lab.get("col") if lab.get("place") != "margin" else cols[0]
            col = col or next((m["col"] for m in g.get("marks") or [] if m.get("col")), cols[0])
            pre.setdefault((rows[0], col), []).append(structure.format_gather_prefix(g, len(rows)))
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
            spans = {sp["cols"][0]: dict(sp, **({"marks": on_span[(rid, sp["cols"][0])]} if (rid, sp["cols"][0]) in on_span else {}))
                     for sp in st["spans"].get(rid, [])}
            out, i = [], 1
            while i < len(cols):
                sp = spans.get(cols[i])
                if sp:
                    v = vals[cols.index(sp["anchor"])] or "_"
                    out.append("".join(pre.get((rid, cols[i]), [])) + v + structure.format_span_suffix(sp))
                    i += len(sp["cols"])
                else:
                    out.append("".join(pre.get((rid, cols[i]), [])) + (vals[i] or "_"))
                    i += 1
            lab = "".join(pre.get((rid, cols[0]), [])) + (vals[0] or ("_" if pre.get((rid, cols[0])) else "")) \
                + (structure.format_span_suffix(spans[cols[0]]) if cols[0] in spans else "")
            say(prefix + " | ".join([lab] + out) + tail)
        return
    el_ = Element(ref).must_exist()
    if a.csv:          # a book's own scripts read --csv: exactly as before
        if getattr(a, "rows", None) or getattr(a, "match", None):
            raise DigaError("--rows/--match print lines of the table as shown; --csv prints it whole")
        return _show(el_, ref.version, True)
    st_ = el_.state(ref.version)
    only = _rows_wanted(st_, getattr(a, "rows", None), getattr(a, "match", None))
    _show(el_, ref.version, False, ref.row, a.no_keys, a.wide, only)
    if only is not None:
        say(f"# {len(only)} of {len(st_['rows'])} lines shown (--rows/--match); the printed head and structure: dig-a show {el_.ref}")
    elif not ref.row and len(st_["rows"]) > 40:
        say("# a few lines only: --rows rA-rB,rC or --match REGEX")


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
    rows = [(r, label_of(st["columns"], c, numfmt.of(el.ref.slug, el.ref)), {k: v for k, v in c.items() if k != label_col}) for r, c in st["rows"].items()]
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
        raise DigaError(pin.header_refused(el, st, key, side) or f"{el.ref} has no header cell '{key}'")
    pad = lambda b, px, py: [max(0, b[0] - px), max(0, b[1] - py), min(1000, b[2] + px), min(1000, b[3] + py)]
    if hc and hc.get("box") and fresh:
        how = "a hand box" if hc.get("how") == "agent" else f"traced: {hc.get('how') or 'pin'}"
        return {"box": pad(hc["box"], 3, 3), "how": f"pinned: this head cell's own box ({how}) (dig-a pin)", "head": hc, "head_own": True,
                "cell_box": list(hc["box"]), **({"cell_poly": hc["poly"]} if hc.get("poly") else {})}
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
    if row and row not in st["rows"]:      # a run of lines is shown whole; a line the table has not is refused
        if ".." not in row:
            order = list(st["rows"])
            raise DigaError(f"{el.ref} has no line {row}" + (f" (lines {order[0]}…{order[-1]})" if order else " (it has no lines)")
                             + "; a run of lines: REF/rA..rB")
        rows = argforms.expand_rows(row, list(st["rows"]), flag=f"{el.ref}/{row}:", one=True)
        got = [w for w in (_where(el, st, r, col) for r in rows) if w]
        if not got:
            return None
        hows = list(dict.fromkeys(w["how"] for w in got))
        return {"box": [min(w["box"][0] for w in got), min(w["box"][1] for w in got), max(w["box"][2] for w in got), max(w["box"][3] for w in got)],
                "how": f"lines {rows[0]}..{rows[-1]}" + (f" ({col})" if col else "") + f": {len(got)} of {len(rows)} placed, the hull of "
                       + "; ".join(hows[:3]) + (f" … ({len(hows) - 3} more ways)" if len(hows) > 3 else ""), "rows": rows}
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
    label = label_of(st["columns"], st["rows"][row], numfmt.of(el.ref.slug, el.ref))
    slug, page = el.ref.slug, el.ref.page
    if (not lib.source(slug)["text_layer"] or lib.source(slug).get("rough_layer") == "ocr") and page not in pdf.ocr_have(slug):
        try:
            pdf.ocr_run(slug, [page])     # a scan (or a junk text layer): OCR this one page so things can be placed on it
        except DigaError:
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
        except DigaError:
            pass
    if el is not None and not ref.row:
        st = el.state()
        if st["kind"] == "table":
            placed = _rows_placed(el, st)
            say(f"# y (permille from the top of the page) of each row of {el.ref}, from the rough layer; ≈ means between its neighbours, not found itself:")
            for rid, cells in st["rows"].items():
                p = placed.get(rid)
                say(f"  {rid}  y {'≈' if p and p['how'].startswith('between') else ' '}{p['y']:6.1f}   {label_of(st['columns'], cells, numfmt.of(el.ref.slug, el.ref))[:60]}" if p else f"  {rid}  y unknown   {label_of(st['columns'], cells)[:60]}")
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
    if a.layout:
        regs = words.regions(ref.slug, ref.page)
        if not regs:
            say(f"  no layout stored for this page (dig-a layout {ref.slug} {ref.page})")
        for r in regs:
            pin.draw_box_or_poly(dr, b, img.size, r["box"], outline=(0, 120, 255), width=3, poly=r.get("poly"), bad_boxes=bad_boxes)
            dr.text((px(r["box"][0], 0) + 4, px(r["box"][1], 1) + 2), f"region:{r['n']} {r['label']} {r['score']:.2f}", fill=(0, 90, 220))
    if a.cells:
        targets = ([Element(ref).must_exist()] if ref.element
                   else [e for e in all_elements(ref.slug, pages={ref.page})
                         if not e.state().get("retired") and e.state().get("base")])
        drawn_els = 0
        for el in targets:
            st_ = el.state()
            side = pin.load(el, st_)
            hand = pin.agent_boxes(el, st_)
            if not side and hand:          # boxes recorded from a file or by hand, never pinned: drawn as they are
                side = {"stale": False, "cells": [
                    {"row": r, "col": k, "box": h["box"], "how": "agent", "status": "agent",
                     **({"poly": h["poly"]} if h.get("poly") else {})}
                    for (r, k), h in hand.items()
                ]}
            unplaced = 0 if side else pin.placement(el)["unplaced"]
            if side or unplaced:           # every cell said to have no box (a null box with its why): the page as drawn is what is reviewed
                pin.record_view(el)
            if not side:
                if ref.element:
                    say(f"  {ref} has no boxes yet (dig-a pin, or pin --from-file)" if not unplaced else
                        f"  {ref}: no cell is boxed; {unplaced} cell{'s' if unplaced > 1 else ''} said why not (a null box with its why)")
                continue
            drawn_els += 1
            if side["stale"] and ref.element:
                say("  the pin is STALE (the element changed since): boxes may not match the cells")
            for c in side["cells"]:
                if ref.element and ref.row and c["row"] != ref.row:
                    continue
                col = STATUS_COLOURS.get("agent" if c.get("how") == "agent" else c["status"], (200, 0, 160))
                pin.draw_box_or_poly(dr, b, img.size, c["box"], outline=col, width=1 if c["how"] == "grid" else 2,
                                     poly=c.get("poly"), bad_boxes=bad_boxes)
            heads = ([h for h in side.get("header") or [] if h.get("box") and h.get("cols")]
                     if (not ref.element or ref.row in (None, "header")) else [])
            if heads:              # the printed head's cells (the unit's list asks to look at them with --cells): purple, the one named thick
                for h in heads:
                    mine = bool(ref.element and ref.row == "header" and ref.col == pin.side_header_key(h, st_, side))
                    pin.draw_box_or_poly(dr, b, img.size, h["box"], outline=(150, 0, 210), width=4 if mine else 2,
                                         poly=h.get("poly"), bad_boxes=bad_boxes)
                if ref.element:
                    say(f"  head cells: {len(heads)} boxes drawn in purple" + (f", header/{ref.col} thick" if ref.row == "header" and ref.col else ""))
            have = {(c["row"], c["col"]) for c in side["cells"]}
            n_hand = 0
            for (r, k), h in hand.items():        # a hand box of a cell the pin holds no entry for (a text column it did not place): drawn too
                if (r, k) in have or (ref.element and ref.row and r != ref.row) or not h.get("box"):
                    continue
                pin.draw_box_or_poly(dr, b, img.size, h["box"], outline=STATUS_COLOURS.get("agent", (0, 170, 200)), width=2,
                                     poly=h.get("poly"), bad_boxes=bad_boxes)
                n_hand += 1
            if n_hand and ref.element:
                say(f"  {n_hand} hand boxes of cells the pin holds no entry for are drawn too (cyan)")
            for (r, k), h in hand.items():
                if ref.element and ref.row and r != ref.row:
                    continue
                for part in h.get("parts") or []:        # a text printed in pieces: each piece, inside the hull drawn above
                    pin.draw_box_or_poly(dr, b, img.size, part, outline=(0, 90, 200), width=2, bad_boxes=bad_boxes)
            for l in side.get("unclaimed", {}).get("lines", []):
                if l.get("poly") and len(l["boxes"]) == 1:
                    pin.draw_box_or_poly(dr, b, img.size, l["boxes"][0], outline=(255, 0, 200), width=3,
                                         poly=l.get("poly"), bad_boxes=bad_boxes)
                else:
                    for bx in l["boxes"]:
                        pin.draw_box_or_poly(dr, b, img.size, bx, outline=(255, 0, 200), width=3, bad_boxes=bad_boxes)
        if drawn_els:
            if not ref.element:
                say(f"  {drawn_els} element{'s' if drawn_els != 1 else ''} drawn on page {ref.page}")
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
        raw += [ln.split("#", 1)[0].strip() for ln in Path(a.list).read_text(encoding="utf-8").splitlines()]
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
        raise DigaError("name what to view: a page, element, row or cell (REF), several cells (REF REF …), or --list FILE")
    return out


_PAGE_IMG_CACHE: dict[tuple[str, int, int], object] = {}


def _page_image(slug: str, page: int, dpi: int, docs: dict):
    from PIL import Image
    blob = lib.blob(slug)
    key = (str(blob), page, dpi)
    im = _PAGE_IMG_CACHE.get(key)
    if im is not None:
        return im
    doc = docs.get(slug)
    if doc is None:
        import pymupdf
        doc = pymupdf.open(blob)
        docs[slug] = doc
    pix = doc[page - 1].get_pixmap(dpi=dpi)
    im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    if len(_PAGE_IMG_CACHE) >= 2:
        _PAGE_IMG_CACHE.pop(next(iter(_PAGE_IMG_CACHE)))
    _PAGE_IMG_CACHE[key] = im
    return im


def _frame_im(img, crop, frame, colour, poly=None):
    from PIL import ImageDraw
    img = img.copy()
    pin.draw_box_or_poly(ImageDraw.Draw(img), crop, img.size, frame, outline=colour, width=2, poly=poly, clamp=True)
    return img


def _cell_tile(ref: Ref, dpi: int, cache: dict | None = None, docs: dict | None = None, in_memory: bool = False) -> dict:
    """One cell of a contact sheet: its crop as `dig-a view REF/ROW/COL` shows it (the cell's box with room around it, framed), its
    stored value and the word the page's OCR has there."""
    el_key = f"{ref.slug}/p{ref.page}/{ref.element}"
    if cache is not None and el_key in cache:
        el, st, side = cache[el_key]
    else:
        el = Element(ref).must_exist()
        st = el.state()
        side = pin.load(el, st)
        if cache is not None:
            cache[el_key] = (el, st, side)
    where = _where(el, st, ref.row, ref.col)
    value = (st["rows"].get(ref.row) or {}).get(ref.col) if ref.row and ref.col else None
    tok = next((c.get("token") for c in (side or {}).get("cells") or [] if c["row"] == ref.row and c["col"] == ref.col), None) if (ref.row and ref.col) else None
    out = {"ref": str(ref), "value": value, "ocr": tok, "image": None, "im": None, "how": (where or {}).get("how") or "not placed on the page"}
    if not where:
        return out
    box = list(where["box"])
    if ref.col:             # room around a cell, as dig-a view gives it (a digit or raised key at the box's edge is not cut off)
        w, h = box[2] - box[0], box[3] - box[1]
        px, py = max(14.0, 0.4 * w), max(5.0, 0.6 * h)
        box = [round(max(0, box[0] - px), 1), round(max(0, box[1] - py), 1), round(min(1000, box[2] + px), 1), round(min(1000, box[3] + py), 1)]
    cell = _cell_frame(el, st, ref.row, ref.col, where) if (ref.row and ref.col and "head" not in where) else None
    if in_memory and docs is not None:
        pg_im = _page_image(ref.slug, ref.page, dpi, docs)
        W, H = pg_im.size
        x0, y0 = max(0, int(box[0] * W / 1000)), max(0, int(box[1] * H / 1000))
        x1, y1 = max(x0 + 1, min(W, int(box[2] * W / 1000))), max(y0 + 1, min(H, int(box[3] * H / 1000)))
        tile_im = pg_im.crop((x0, y0, x1, y1))
        if cell:
            tile_im = _frame_im(tile_im, box, cell["box"], (255, 0, 160) if cell["own"] else (255, 140, 0), poly=cell.get("poly"))
        out["im"] = tile_im
        return out
    doc = None
    if docs is not None:
        doc = docs.get(ref.slug)
        if doc is None:
            import pymupdf
            doc = pymupdf.open(lib.blob(ref.slug))
            docs[ref.slug] = doc
    img = pdf.render(lib.blob(ref.slug), ref.page, lib.cache_dir(ref.slug) / (f"p{ref.page:04d}@{dpi}_" + "-".join(str(int(v)) for v in box) + ".png"), dpi, box, doc=doc)
    if cell:
        img = _frame(img, box, cell["box"], (255, 0, 160) if cell["own"] else (255, 140, 0), poly=cell.get("poly"))
    out["image"] = img
    return out


def _sheet_cols(n: int, tw: int, th: int, cols: int | None = None) -> int:
    if cols:
        return max(1, min(cols, n))
    px = _layout_px()
    fit = lambda c: min(1.0, px / (c * (tw + 10)), px / (-(-n // c) * (th + 10)))
    return max(range(1, n + 1), key=lambda c: (round(fit(c), 3), -(c * -(-n // c) - n), -c))


def _contact_sheet(refs: list[str], a, dst: Path | None = None) -> None:
    """Several cells in one image (c027, c227, c230): each crop under a label with its number, its cell, the value stored and the OCR's
    word, so a list of cells is looked at in one image, not one image a cell. Prints the image's path and the same labels as text."""
    import hashlib
    from PIL import Image, ImageDraw, ImageFont
    dpi = a.dpi or 400
    el_cache: dict = {}
    docs: dict = {}
    parsed_refs = [Ref.parse(r).need("page", "element") for r in refs]
    same_page = len(parsed_refs) >= 3 and len({(r.slug, r.page) for r in parsed_refs}) == 1
    try:
        tiles = [_cell_tile(r, dpi, cache=el_cache, docs=docs, in_memory=same_page) for r in parsed_refs]
    finally:
        for d in docs.values():
            d.close()
    try:
        font = ImageFont.load_default(size=14)
    except TypeError:          # an older Pillow: its one small font
        font = ImageFont.load_default()
    common_ = os.path.commonprefix([t["ref"].rsplit("/", 2)[0] + "/" for t in tiles])
    short = common_ if common_.count("/") >= 3 else tiles[0]["ref"].split("/", 1)[0] + "/"
    label = lambda i, t, whole=False: (f"{i}. {t['ref'] if whole else t['ref'][len(short):]}  stored {t['value']!r}  "
                                       + (f"OCR {t['ocr']!r}" if t["ocr"] is not None else "OCR: no word"))
    dense = len(tiles) > 12
    tile_label = (lambda i, t: f"{i}. {t['ref'][len(short):]} {t['value']!r}" + (f" [{t['ocr']}]" if t["ocr"] is not None else "")) if dense else (lambda i, t: label(i, t))
    ims = [t["im"] if t.get("im") is not None else (Image.open(t["image"]).convert("RGB") if t["image"] else None) for t in tiles]
    maxw = 900
    ims = [im.resize((maxw, max(1, round(im.height * maxw / im.width)))) if im is not None and im.width > maxw else im for im in ims]
    lab_h = 22
    tw = max([im.width for im in ims if im is not None] + [round(font.getlength(tile_label(k, t))) + 8 for k, t in enumerate(tiles, 1)])
    th = max([im.height for im in ims if im is not None] + [40]) + lab_h
    n = len(tiles)
    cols = _sheet_cols(n, tw, th, a.cols)
    rows_n = (n + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (tw + 10), rows_n * (th + 10)), "white")
    dr = ImageDraw.Draw(sheet)
    for k, (t, im) in enumerate(zip(tiles, ims), 1):
        x0, y0 = ((k - 1) % cols) * (tw + 10), ((k - 1) // cols) * (th + 10)
        dr.text((x0 + 3, y0 + 3), tile_label(k, t), fill=(200, 0, 0), font=font)
        if im is not None:
            sheet.paste(im, (x0, y0 + lab_h))
        else:
            dr.text((x0 + 3, y0 + lab_h + 5), f"not placed on the page ({t['how']})", fill=(90, 90, 90), font=font)
        dr.rectangle([x0, y0, x0 + tw + 4, y0 + th + 4], outline=(200, 200, 200))
    cap = _shown_px()
    shown = min(1.0, (cap - 1) / max(sheet.size)) if cap else 1.0
    if shown < 1:
        sheet = sheet.resize((max(1, int(sheet.width * shown)), max(1, int(sheet.height * shown))), Image.LANCZOS)
    slug = Ref.parse(refs[0]).slug
    out = lib.cache_dir(slug) / f"cells_{hashlib.sha1(('|'.join(refs) + str(dpi) + str(cols)).encode()).hexdigest()[:12]}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    from . import guide as G
    G.log("picture", ref=refs[0], cells=refs, path=str(out), out=str(dst) if dst else None, dpi=int(dpi * shown), asked=dpi)
    say(str(_put_out(out, dst)), f"  {n} cells at {dpi} dpi, {cols} a row; the frame is the cell's own box (magenta) or its row's (orange):")
    if shown < 1:
        per = max(1, int(cap // (tw + 10)) * int(cap // (th + 10)))
        say(f"  shrunk to {shown:.0%} (about {int(dpi * shown)} dpi): a picture is shown to you at most {cap} px on its long side, "
            f"and {n} cells at {dpi} dpi do not fit; at most {per} of these cells fit one picture at {dpi} dpi (two views)")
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
                raise DigaError(f"{el.ref} has no row {ref.row}")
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
            raise DigaError(f"{r}: name cells (REF/ROW/COL), a row (REF/ROW), or the element with --open (its held cells and doubts)")
    if len(out) > a.max:
        raise DigaError(f"{len(out)} cells: more than --max {a.max}; name fewer, or raise --max (each costs a vision-model call)")
    return out


def cmd_crossread(a):
    """R108: the readers, not your eye, on given cells: each cell's crop described by the vision model and read by the local OCR,
    compared with the stored value and the table's arithmetic, one verdict a cell (docs/readers.md "Asking the readers about cells")."""
    from . import crossread as X
    import time as _t
    if a.box:          # a region of a page: its text by both families
        a.ref = (a.ref or [""])[0]
        ref = Ref.parse(a.ref).need("page")
        r = X.region(ref.slug, ref.page, _box(a), provider=a.reader or "vlm", ocr=not a.no_ocr)
        from . import guide as G
        G.log("crossread", ref=a.ref, box=r.get("box"))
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
    use_local = (a.reader is None and readers.is_custom(readers.default_reader())) or (
        a.reader is not None and readers.is_custom(a.reader)
    )
    res = X.crossread(
        cells,
        provider=a.reader,
        ocr=not a.no_ocr,
        vlm=not a.no_vlm,
        parallel=a.parallel,
        describe=not use_local,
    )
    sec = _t.time() - t0
    from . import guide as G
    for it in res:             # R121: what the readers looked at in this run (the next step and the readers-first hint read it)
        c = it.get("cell") or it.get("ref")
        G.log("crossread", cell=str(c) if c else None, ref=str(c) if c else None, verdict=it.get("verdict"), box=it.get("box"))
    if a.json:
        print(json.dumps([{k: v for k, v in it.items() if k not in ("el",)} for it in res], ensure_ascii=False, indent=1))
        return
    settled: dict = {}          # LOOK cells whose evidence says a sum of their table settles them, by table
    for it in res:
        say(X.line(it))
        if it["verdict"] == "look" and it.get("row") and it.get("col"):      # R132: the sums and the other places, at the doubt
            try:
                from . import aligned
                reads = [x for x in [(it.get("vlm") or {}).get("text"), *((it.get("ocr") or {}).values())] if isinstance(x, str) and x]
                tref = it["ref"].rsplit("/", 2)[0]
                e_ = Element(Ref.parse(tref))
                C_ = aligned.evidence(e_)
                ev_ = C_.cell(it["row"], it["col"], reads) if C_.table else None
                for ln in (C_.lines(ev_) if ev_ else []):
                    say(f"      {ln}")
                    if ln.startswith("arithmetic settles it"):
                        settled[tref] = settled.get(tref, 0) + 1
            except Exception:          # noqa: BLE001
                pass
    n_look = sum(1 for it in res if it["verdict"] == "look")
    calls = sum(1 for it in res if it.get("vlm"))
    say(f"{len(res)} cells: {len(res) - n_look} agree, {n_look} to look at (dig-a view CELL CELL … for one contact sheet of those); "
        f"{calls} vision-model calls, {sec:.0f} s")
    if settled:
        say(f"  of the {n_look} to look at, {sum(settled.values())} need no look: a sum of their table settles them (each says "
            "'arithmetic settles it'); all at once: " + "; ".join(f"dig-a readings {t} --settle-strong --apply" for t in settled))


def _layout_px() -> int:
    from .runner import config
    return int(config().get("view", {}).get("shown_px") or 2000)


def _shown_px() -> int | None:
    from . import guide as G
    return _layout_px() if G.in_run() else None


def _fit_shown(blob, page: int, dpi: int, box, cap: int | None) -> tuple[int, tuple[int, int]]:
    w, h = pdf.size_at(blob, page, dpi, box)
    return (dpi if not cap or max(w, h) <= cap else max(10, int(dpi * (cap - 1) / max(w, h)))), (w, h)


def _shown_line(asked: int, dpi: int, size: tuple[int, int], box, cap: int) -> str:
    b = box or [0, 0, 1000, 1000]
    tall = size[1] >= size[0]
    lim = int(((b[3] - b[1]) if tall else (b[2] - b[0])) * cap / max(size))
    return (f"  rendered at {dpi} dpi, not {asked}: a picture is shown to you at most {cap} px on its long side (a larger one is "
            f"shrunk to that), and {asked} dpi of this box is {size[0]}x{size[1]} px. For {asked} dpi: a box at most {lim} permille "
            f"{'tall' if tall else 'wide'}, or two views")


def _view_out(a) -> Path | None:
    if not getattr(a, "out", None):
        return None
    from . import guide as G
    dst = Path(a.out).expanduser().resolve()
    run = G._path()
    where = f"a .png in your run folder ({run.parent})" if run else "a new .png outside the library's sources"
    if dst.suffix.lower() != ".png":
        raise DigaError(f"--out {a.out}: name {where}; the picture is written there")
    if dst.is_relative_to((lib.home() / "sources").resolve()):
        raise DigaError(f"--out {a.out}: under the library's sources, where the record's own pictures are kept; name {where}")
    if run and not dst.is_relative_to(run.parent.resolve()):
        raise DigaError(f"--out {a.out}: outside this run's folder; name {where}")
    if not run and dst.exists():
        raise DigaError(f"--out {a.out}: a file is there already, and outside a run --out replaces nothing; name {where}")
    dst.unlink(missing_ok=True)
    return dst


def _put_out(src: Path, dst: Path | None) -> Path:
    if not dst:
        return src
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    return dst


def cmd_view(a):
    refs = _view_refs(a)
    dst = _view_out(a)
    from . import guide as G
    for r_ in refs:            # R121: the pictures made in this run (a review of boxes needs one; readers come first)
        rr = Ref.parse(r_)
        G.log("view", ref=r_, element=f"{rr.slug}/p{rr.page}/{rr.element}" if rr.element else None,
              cells=bool(getattr(a, "cells", False)), out=bool(dst))
    if len(refs) == 1:
        rr = Ref.parse(refs[0])
        h_ = G.read_first_hint(refs[0], whole=not rr.row and not rr.col and not getattr(a, "cells", False))
        if h_:
            print(h_, file=sys.stderr)
    if len(refs) > 1 or getattr(a, "list", None):
        return _contact_sheet(refs, a, dst)
    a.ref = refs[0]
    ref = Ref.parse(a.ref).need("page")
    if a.ys:
        _print_ys(ref, _box(a), Element(ref).must_exist() if ref.element else None)
        if not a.grid:
            return
    where = {"box": _box(a), "how": "the box given"} if a.box else None
    if not where and ref.element:
        el = Element(ref).must_exist()
        ids = [c["id"] for c in el.state()["columns"]]
        if ref.col and ref.row != "header" and ref.col not in ids:
            raise DigaError(f"{el.ref} has no column {ref.col} (columns: {', '.join(ids[:12])}{' …' if len(ids) > 12 else ''})")
        where = _where(el, el.state(), ref.row, ref.col)
    box = where["box"] if where else None
    if box and a.pad:
        box = [max(0, box[0] - a.pad), max(0, box[1] - a.pad), min(1000, box[2] + a.pad), min(1000, box[3] + a.pad)]
    elif box and ref.col and not a.box and not (where and ("head" in where and not where.get("head_own") or where.get("rows"))):
        # a cell's box is its word's, fitted to the ink: a digit at the edge was cut off (c111, c112: '1 644' looked like '1 614').
        # Show it with room around it: a third of its width each side (at least 8 permille), half its height above and below.
        w, h = box[2] - box[0], box[3] - box[1]
        px, py = max(8.0, 0.35 * w), max(5.0, 0.6 * h)
        box = [round(max(0, box[0] - px), 1), round(max(0, box[1] - py), 1), round(min(1000, box[2] + px), 1), round(min(1000, box[3] + py), 1)]
    band = bool(where and "head" in where and not where.get("head_own"))     # a head cell with no box: the head band, not a word
    asked = a.dpi or ((500 if ref.col and not a.box and not band and not (where or {}).get("rows") else 300) if box else 110)      # a cell at 500 dpi: 400 still showed 1 644 as 1 614 (c112)
    cap = _shown_px()
    dpi, size = _fit_shown(lib.blob(ref.slug), ref.page, asked, box, cap)
    name = f"p{ref.page:04d}@{dpi}" + ("_" + "-".join(str(int(v)) for v in box) if box else "") + ".png"
    out = pdf.render(lib.blob(ref.slug), ref.page, lib.cache_dir(ref.slug) / name, dpi, box)
    cell = _cell_frame(el, el.state(), ref.row, ref.col, where) if (ref.col and ref.row and box and not a.box and where) else None
    if where and where.get("head_own") and not (a.plain or a.layout or a.cells or a.grid):
        out = _frame(out, box, where["cell_box"], (255, 0, 160), poly=where.get("cell_poly"))       # the head cell's own box, framed as a body cell's is
    if cell and not (a.plain or a.layout or a.cells or a.grid):
        # a cell's crop shows its neighbours' lines too (mappas c019, c022, c024): the cell's own box is framed on a copy, so the
        # plain crop's cache stays as it was (--plain gives it)
        out = _frame(out, box, cell["box"], (255, 0, 160) if cell["own"] else (255, 140, 0), poly=cell.get("poly"))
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
    say(str(_put_out(out, dst)))
    G.log("picture", ref=a.ref, path=str(out), out=str(dst) if dst else None, dpi=dpi, asked=asked, box=box)
    say(f"  pdf page {ref.page}" + (f", box {box} ({where['how']})" if box else ", whole page"
        + (" (could not place this on the page; pass --box x0 y0 x1 y1 in permille to zoom)" if ref.row else "")))
    if dpi < asked:
        say(_shown_line(asked, dpi, size, box, cap))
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
    h_ = G.out_hint(bool(dst))
    if h_:
        say(h_)


def _cell_frame(el, st, row, col, where) -> dict | None:
    """The box a cell view frames, before the view's padding: the cell's own (its pinned word, or the rough layer's word of its
    value), else only its row's (the hull of the row's pinned cells, or the row's band). With the settled value and the row's label."""
    if row not in st["rows"]:
        return None
    from .timeline import _where as said_where
    out = {"value": st["rows"][row].get(col) or "", "where": said_where(st, row, col, numfmt.of(el.ref.slug, el.ref))}
    side = pin.load(el, st)
    if side and not side["stale"]:
        mine = [c for c in side["cells"] if c["row"] == row and c["col"] == col and c.get("how") in pin.BOXED]
        own = bool(mine)
        mine = mine or [c for c in side["cells"] if c["row"] == row]
        if mine:
            b = [min(c["box"][0] for c in mine), min(c["box"][1] for c in mine), max(c["box"][2] for c in mine), max(c["box"][3] for c in mine)]
            poly = mine[0].get("poly") if (own and len(mine) == 1) else None
            return {**out, "box": b, "own": own, "how": "pinned: " + ("this cell's word" if own else "the hull of the row's cells"),
                    **({"poly": poly} if poly else {})}
    how = where.get("how") or ""
    if how in pdf.LOCATE_WORD:      # the rough layer found the value itself: its word, without locate's padding
        p = pdf.LOCATE_PAD
        b = where["box"]
        return {**out, "box": [b[0] + p if b[0] > 0 else 0, b[1] + p if b[1] > 0 else 0, b[2] - p if b[2] < 1000 else 1000,
                               b[3] - p if b[3] < 1000 else 1000], "own": True, "how": how}
    return {**out, "box": list(where["box"]), "own": False, "how": how}


def _frame(out: Path, crop, frame, colour, poly=None) -> Path:
    """A thin frame drawn round `frame` (or `poly`, in permille of the page) on a copy of the crop `out` (of the page's box `crop`)."""
    from PIL import Image, ImageDraw
    img = Image.open(out).convert("RGB")
    pin.draw_box_or_poly(ImageDraw.Draw(img), crop, img.size, frame, outline=colour, width=2, poly=poly, clamp=True)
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
                    if not printed.same_number(was, now, F) and not (was == "" and now == ""):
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
                         or first["method"]["reader"] in readers.configured() or readers.is_custom(first["method"]["reader"]), "first_at": first_ev.get("at"), "total": total, "wrong": wrong,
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
    old = os.environ.get("DIGA_HOME")
    os.environ["DIGA_HOME"] = a.other
    try:
        other_el = Element(lib.Ref(ref.slug, ref.page, ref.element))
        if not other_el.exists():
            raise DigaError(f"{a.other} has no {ref}")
        theirs = other_el.state()
    finally:
        if old is None:
            os.environ.pop("DIGA_HOME")
        else:
            os.environ["DIGA_HOME"] = old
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
            if not printed.same_number(x.strip(), y.strip(), numfmt.of(ref.slug)):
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
        raise DigaError(f"{slug}/p{page}: {r['why']}")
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
        raise DigaError(f"{el.ref} has no row '{ref.row}' (rows: {', '.join(list(now['rows'])[:6])}…)")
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
    say(f"  read by  {m['reader']}" + (f" / {readers.model_of(m)}" if readers.model_of(m) else "") + (f" — {m['how']}" if m.get("how") else "")
        + f", {rd['made'][:10]}, reading {rd['id']}, for {rd['by']}")
    for rid, vals in others.items():
        say(f"  also     reading {rid} has " + ", ".join(f"{c}='{v}'" for c, v in vals.items()))
    for e in events:
        k = e["event"]
        if k == "correct":
            say(f"  n{e['n']} corrected {e['col']}: '{e['before']}' -> '{e['after']}' by {e['by']}, {e['at'][:10]} — {e['reason']}"
                + (f" [seen: {e['seen']}]" if e.get("seen") else " [not seen: decided by vote of readings]" if (e.get("evidence") or {}).get("basis") == "vote"
                   else f" [not looked at: {reconciled_words(e['evidence'])}]" if (e.get("evidence") or {}).get("basis") == "reconciled" else "")
                + (f" [crop: {el.dir / e['evidence']['crop']}]" if isinstance((e.get("evidence") or {}).get("crop"), str)
                   else f" [looked at {(e['evidence']['crop'] or {}).get('dpi') or '?'} dpi: " + ", ".join(f"{k}={v}" for k, v in ((e['evidence']['crop'] or {}).get('saw') or {}).items()) + "]"
                   if isinstance((e.get("evidence") or {}).get("crop"), dict) else ""))       # c007: a move records what was seen, not a file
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
        rows = argforms.expand_rows(a.rows, ids) if a.rows else None
        cols = span(a.cols, [c["id"] for c in st["columns"]])
    except ValueError:
        raise DigaError(f"--rows/--cols must name ids of {el.ref} as `dig-a show` prints them (rows {ids[0]}..{ids[-1]})")
    tol = checks.tolerance(a.tol)
    by = lib.who(a.by or "dig-a identity")
    failed = 0
    for expr in a.exprs:
        try:
            res = checks.check_identity(st, expr, numfmt.of(el.ref.slug, el.ref), tol, rows, cols)
        except ValueError as e:
            raise DigaError(str(e))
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
            raise DigaError("REF --issue iNNN --why … [--evidence …]: the doubt to code (dig-a issues lists them)")
        _no_dry_run(a, "reasons", "--backfill", "records the doubt's codes")
        why, evidence = _codes_of(a)
        if a.why is None and a.evidence is None and getattr(a, "cites", None):      # R52: only citations added to the doubt
            ev = el.cite(_cites_of(el, a), lib.who(a.by), issue=a.issue)
            say(f"{el.ref} {a.issue}: " + (f"cites {_cites_say(ev['cites'])}" if ev else "already cites that"))
            return
        if "other" in why + evidence and not a.text:
            raise DigaError("'other' needs --text saying why: it is counted for a project step")
        el.reason(a.issue, lib.who(a.by), why=why if a.why is not None else None, evidence=evidence if a.evidence is not None else None, text=a.text,
                  cites=_cites_of(el, a))
        say(f"{el.ref} {a.issue}: why {', '.join(why) or '-'}; evidence {', '.join(evidence) or '-'}")
        return
    v = reasons.vocab()
    for axis in ("why", "evidence", "check"):
        say(f"{axis}:" + ("   (from found_by, never typed)" if axis == "check" else ""))
        for c, d in v[axis].items():
            say(f"  {c:15s} {d['label']:15s} [{d['group']}] {d['means']}")


def _no_dry_run(a, cmd: str, works_with: str, records: str) -> None:
    """--dry-run given where the call records at once: refused, never ignored, so an agent that meant to try records nothing."""
    if getattr(a, "dry_run", False):
        raise DigaError(f"dig-a {cmd}: --dry-run works only with {works_with}; this call {records} at once and has no dry run, so "
                         f"nothing was recorded. Drop --dry-run to record it, or look first without changing anything ({_LOOK[cmd]})")


_LOOK = {"cite": "dig-a log REF shows the doubt and what it cites now", "part": "dig-a part REF with no other option says what it is part of",
         "name": "dig-a name REF with no other option says its name", "reasons": "dig-a issues REF shows the doubt and its codes"}


def cmd_cite(a):
    """R52 citations and R36 footnote marks. REF --issue iNNN | --note-n N --cites …: add citations. BOOK --backfill [--dry-run]: link the
    explanations written before citations to the footnote they name. BOOK --marks: footnote marks linked to a footnote, per book.
    BOOK --uncited: settlements and notes that name a footnote, heading or table with no citation."""
    from . import cite
    if a.ref and "/" in a.ref and not (a.backfill or a.marks or a.uncited):
        ref = Ref.parse(a.ref).need("page", "element")
        el = Element(ref).must_exist()
        if not a.cites or not (a.issue or a.note_n):
            raise DigaError("REF --issue iNNN (or --note-n N) --cites TARGET [--cites …]")
        _no_dry_run(a, "cite", "BOOK --backfill", "records the citation")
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
            raise DigaError("give --printed \"Table 57C · title\" (as the page prints it) or --ours \"short description\" (docs/names.md)")
        _no_dry_run(a, "name", "BOOK --backfill", "records the name")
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
        raise DigaError(f"say why with --why CODE[,CODE] (R45): {reasons.listing('why')}. None fits: --why other, and --reason says it.")
    ws = _waits_of(el, a)
    reason = facts.short(a.reason, "--reason")
    fact = facts.build(el, st, ref.row, ref.col, "doubted", (st["rows"].get(ref.row) or {}).get(ref.col) if ref.row and ref.col else None,
                       facts.spec_of(a))          # R114: what the doubt rests on, as fields dig-a checks
    iss = el.issue(ref.row, ref.col, reason, lib.who(a.by), found_by=a.found_by, why=why, evidence=evidence, cites=_cites_of(el, a, st),
                   fact=fact)
    say((f"raised {iss['id']} on {ref}: {a.reason}" + (f"  [{', '.join(iss.get('why') or [])}]" if iss.get("why") else "")) if iss else
        "not raised: " + _doubt_on_record(el, ref, el.same_doubt(ref.row, ref.col, a.found_by, st=el.state()), "…"))
    if iss:
        _record_waits(el, [iss["id"]], ws, lib.who(a.by), a, a.reason)
        if fact:
            say(f"  fact: {facts.say(fact)}")


def cmd_misfit(a):
    """A book's own check does not fit a place the print shows right (misfits.py): REF/ROW[/COL] --seen --crop --because records the
    claim; SLUG lists the claims; --withdraw (the unit), --taught or --refused (the book's step) answers one."""
    from . import harness as H, misfits as MF, runner
    run, _ = runner.active_run()
    rid = (run or {}).get("id")
    who = lib.who(a.by)
    answer = next(((k, getattr(a, k)) for k in ("withdraw", "taught", "refused") if getattr(a, k, None)), None)
    if answer:
        slug = lib.source(a.ref.split("/")[0])["slug"]
        kind, cid = answer
        if kind != "withdraw" and run and run.get("kind") in ("unit", "refresh", "comments", "triage", "review"):
            raise DigaError(f"--{kind} is the book's step's answer, on the print, to a unit's claim: a {run['kind']} run does not judge "
                             f"it (its own claim it may take back: --withdraw {cid})")
        if not (a.how or "").strip():
            raise DigaError(f"--{kind} needs --how: " + {"withdraw": "why the claim no longer holds (the check passes there)",
                                                          "taught": "what the check now reads there, and on which pages",
                                                          "refused": "what the print shows that the check was right about, for the unit"}[kind])
        e = MF.answer(slug, cid, {"withdraw": "withdrawn"}.get(kind, kind), facts.short(a.how, "--how"), who, rid)
        say(f"{cid} {e['answer']}" + ("; it is no longer given to the book's check: a unit accepted with it pending is rechecked "
                                      "under the check as it stands" if kind != "withdraw" else ""))
        return
    ref = Ref.parse(a.ref)
    if ref.page is None:            # the book's claims
        cs = MF.claims(ref.slug)
        h, st, _ = H.state(ref.slug)
        if not cs:
            say(f"{ref.slug}: no misfit claims")
        for c in cs.values():
            if a.open and c["state"] != "open":
                continue
            uid = MF.unit_of(st, c["ref"])
            say(f"{MF.say(c)}  [{c['state']}" + (f" by {c.get('answered_by')}: {c.get('how')}" if c["state"] != "open" else
                                                    f"; unit {uid}, {'accepted, check pending' if (st.get(uid) or {}).get('state') == 'done' else 'not accepted'}")
                + f"; claimed by {c.get('by')}]")
        return
    ref.need("page", "element", "row")
    el = Element(ref).must_exist()
    st = el.state()
    if ref.row not in st["rows"]:
        raise DigaError(f"{el.ref} has no line {ref.row}")
    if ref.col and ref.col not in {c["id"] for c in st["columns"]}:
        raise DigaError(f"{el.ref} has no column {ref.col}")
    if not (lib.source_dir(ref.slug) / "harness.toml").exists() or not (H.load(ref.slug).get("done") or {}).get("checks"):
        raise DigaError(f"{ref.slug} runs no check of its own at hand-in ([done] checks in harness.toml): a claim that a check does not "
                         "fit is about the book's own scripts only; a doubt about the print is `dig-a flag`")
    if not (a.seen or "").strip() or not (a.because or "").strip() or not a.crop:
        raise DigaError("a claim says what the print shows there (--seen), the look it rests on (--crop DPI:WHAT, as dig-a view "
                         "REF --dpi N shows it) and why the check is wrong about it (--because)")
    crops = [facts._crop(x, i) for i, x in enumerate(a.crop, 1)]
    say(f"  line: {label_of(st['columns'], st['rows'][ref.row], numfmt.of(ref.slug))!r}"
        + (f"; cell now {st['rows'][ref.row].get(ref.col)!r}" if ref.col else ""))
    c = MF.record(ref.slug, f"p{ref.page}/{ref.element}/{ref.row}" + (f"/{ref.col}" if ref.col else ""),
                  facts.short(a.seen, "--seen"), facts.short(a.because, "--because"),
                  [{"dpi": x["dpi"], "saw": x["saw"]} for x in crops], who, rid)
    say(f"recorded {c['id']} on {c['ref']}: the book's checks are given it at hand-in ($DIGA_MISFITS); one that reads it sets this "
        "place aside and the unit is accepted with the check pending for the book's step (which answers it on the print). "
        "No person is asked.")


def cmd_check(a):
    el = Element(Ref.parse(a.ref)).must_exist()
    by = lib.who(a.by or "dig-a check")
    if a.dry_run:     # look without writing: no doubt raised or settled (project step 7 left 20 false doubts while testing a rule)
        el._append = lambda *x, **k: {"n": 0, "id": None}
        el.issue = lambda *x, **k: None
        el.resolve = lambda *x, **k: None
        say("dry run: nothing is written")
    st0 = el.state()
    dec = numfmt.of(el.ref.slug, el.ref)          # how the book prints its figures (R80)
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
    # R132: the totals whose block began on a part before, tried over those parts and said. One that does not close under a recorded
    # total gets the doubt on its total that an on-part sum gets (aligned.record_gap, one per sum), unless the gap is on record:
    # said only, it was lost when the doubts on its lines were closed as printed (tabgencom p80/imp r014, p84/exp r039)
    try:
        from . import across as _across, aligned as _al
        try:
            over_gaps = {(g["row"], g["col"]): g for g in _al.open_gaps(el, st0) if g.get("over") and len(g["over"]) > 1}
        except Exception:          # noqa: BLE001
            over_gaps = {}
        for r in _across.continued(el, st0, dec):
            b = (r.get("bad") or [None])[0]
            g = over_gaps.get((r["total"], r["at"])) if b else None
            said_gap = ""
            if b and g and g.get("recorded"):
                said_gap = f"the gap is on record ({g['recorded']})"
            elif b and g and g["recorded_total"] and g.get("relied") and not a.dry_run:
                iss = _al.record_gap(_al.evidence(el, st0), g, by)
                raised += bool(iss)
                said_gap = (f"{iss['id']} raised on the total ({g['relied']})" if iss else "already raised, or looked at and left as printed")
            elif b and g and g["recorded_total"] and g.get("relied"):
                said_gap = f"a doubt on the total would be raised ({g['relied']}; dry run)"
            elif b:
                said_gap = ("no doubt raised: " + ("no total is recorded on this line" if g and not g["recorded_total"] else
                                                   "nothing shows these lines are the total's (no other column adds to its total on "
                                                   "them to the unit, the block sums hereabouts are not known to add to the unit, or "
                                                   "the gap is over 1% of the total)" if g else
                                                   "the evidence does not rely on this sum (a line of it is on record as off, or not fully read)"))
            say(f"row {r['total']}/{r['at']} = sum of {r['n']} lines over {' and '.join(r['over'])} (a block over pages, from {r['start']}"
                + (f"; figures in a rounded unit, within {r['tol']:g}" if r.get("tol") else "") + "): "
                + ("not checked, a line of it is not fully read" if r.get("unchecked") else "holds" if r["matches"] else
                   f"does not close: printed {explain.fmt(b['printed'])}, sum {explain.fmt(b['sum'])} ({_al.off_words(b['printed'] - b['sum'])}); "
                   f"{said_gap}; dig-a readings {el.ref} --rows {r['total']} --all shows each line's evidence" if b else "not compared"))
    except Exception:          # noqa: BLE001  (the parts before cannot be read: said by nothing)
        pass
    # a sum doubt an agent or a book's script raised gets the same attempt, on the sum it is about (Mappas c010: the reviewer saw no
    # possible causes on a total the book script doubted; French c138/c218/c222: listed as 'never tried' after every decision)
    st_now = el.state()
    for i, att in _attempt_others(el, st_now, [i for i in el.open_issues() if explain.raised_elsewhere(i)], rels, dec, side0):
        el.explain(i["id"], att, by)
        say(f"    {i['id']} on {el.ref}/{i['row']}/{i['col']} (raised by {i.get('found_by') or 'hand'}): {att['said'][:400]}")
    st = el.state()
    # printed percentages recomputed from the figures beside them (project step 14, Indisch t225)
    for r in checks.percent_relations(st, numfmt.of(el.ref.slug, el.ref)):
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
    _fmt = numfmt.of(el.ref.slug, el.ref)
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
            except DigaError:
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
            except DigaError:
                pass
        label_col = st["columns"][0]["id"]
        # c010: a label printed once down several lines (a span down: a braced goods name beside its block) stands anywhere on
        # them: TDC centres it, Indisch prints it on the first (judge 74a5); the row's figures may sit that many lines above it
        down = structure.label_down(st)
        measured = pdf.offsets(slug, page, [(r, label_of(st["columns"], c, numfmt.of(slug)), {k: v for k, v in c.items() if k != label_col},
                                             down.get(r, 0)) for r, c in st["rows"].items()])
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
    stray_figs = checks.figure_in_text_column(st) if st["kind"] == "table" else []
    for sf in stray_figs:
        iss = el.issue(sf["row"], sf["col"],
                       f"pure figure {sf['val']!r} in text column {sf['col']}: shifted or duplicated from an adjacent column? Look at the page and fix or confirm",
                       by, found_by="check:shape")
        raised += bool(iss)
        say(f"    shape: {el.ref}/{sf['row']}/{sf['col']} holds figure {sf['val']!r} in text column {sf['col']}" + ("" if iss else "  (already raised)"))
    merged = [m for m in checks.merged_columns(st) if not m["kept"]] if st["kind"] == "table" else []
    for m in merged:
        iss = el.issue(None, m["col"], merged_column_text(el, m), by, found_by="check:columns", detail={k: m[k] for k in ("lines", "filled", "k")})
        raised += bool(iss)
        say(f"    columns: {m['col']} holds {m['k']} figures set apart by space in {m['lines']} of {m['filled']} lines: likely a merged column"
            + ("" if iss else "  (already raised)"))
    say(f"shape: {len(shape)} lines with an unusual count of filled cells, {len(empty)} columns empty throughout, {len(gaps)} columns empty in a regular pattern of lines"
        + (f", {len(merged)} columns that hold several figures a cell" if merged else ""))
    from . import legend as _G
    typed_parts = _G.type_parts(el, st)
    for p in typed_parts:
        iss = el.issue(p["row"], p["col"], _G.type_part_text(p).replace("REF", f"{el.ref}/{p['row']}/{p['col']}"), by, found_by="check:type",
                       detail={"part": "type", "stored": p["stored"], "readings": p["readings"], "entries": p["entries"]})
        raised += bool(iss)
    if typed_parts:
        say(f"type: {len(typed_parts)} cells whose type the readings asked to keep it disagree on, where the legend gives it a meaning")
    braces = checks.brace_cells(st, dec) if st["kind"] == "table" else []      # R127: a brace read into a cell, a label it lost
    for f in braces:
        iss = el.issue(f["row"], f["col"], checks.brace_text(f), by, found_by="check:brace", detail={"kind": f["kind"], "parent": f.get("parent")})
        raised += bool(iss)
        say(f"    brace: {el.ref}/{f['row']}/{f['col']} {f['kind']}: {f['text'][:40]!r}" + ("" if iss else "  (already raised)"))
    if braces:
        say(f"braces: {len(braces)} cells a brace was read into or whose label lost the label beside a brace (docs/faithful.md 'Braces')")
    placed = placed | {(o["row"], None) for o in shape} | {(None, c) for c in empty} | {(None, g["col"]) for g in gaps} \
        | {(f["row"], f["col"]) for f in braces} | {(p["row"], p["col"]) for p in typed_parts}
    # a yield that does not add raises no doubt, and does not close one either: it is no sum (checks.rate_column)
    still = {(b["row"], b["col"]) for r in rels for b in r["bad"] + (r.get("rate") or [])} | placed | set(figured)
    pin_keys, pin_live = _check_pin(el, st, by, say)
    raised += pin_keys[0]
    now = el.state()
    for i in el.open_issues():
        if held_by_restoring(now, i):
            # the cell is restored by this doubt's value and claim (R82): a sum that holds now holds with that value, not with the print
            if i["found_by"].startswith("check:"):
                say(f"kept {i['id']} on {i['row']}/{i['col']}: restored to {i['use']} by a claim dig-a checks; the sum holds with that value")
            continue
        if last_doubt_of_held(el, i):          # a held figure keeps its last doubt
            continue
        if i["found_by"] in ("check:typed", "check:move"):
            # R111: a typed figure the readers do not confirm is no arithmetic: a sum that holds does not settle it. R119: nor a figure
            # (or a label) an import put elsewhere than the reader read it: the print settles it (judge 20261123T165852-judge-30be)
            continue
        if i["found_by"] == "check:unclaimed":
            if not pin_live:
                continue
            el.resolve(i["id"], "closes now", by, note=f"the unheld-line check of the pin is retired: the page's printed lines no part holds "
                       f"are asked by place (dig-a coverage {el.ref.slug}/p{el.ref.page}), at hand-in and in the unit's refresh")
            say(f"settled {i['id']}: lines no part holds are asked by place now (dig-a coverage {el.ref.slug}/p{el.ref.page})")
            continue
        if i["found_by"] == "check:slip":
            # a slipped run is one doubt by its key (lines, shift): it closes when the page no longer shows that run
            if slip_live and (i.get("detail") or {}).get("key") not in slip_keys:
                el.resolve(i["id"], "closes now", by, note=f"at v{el.version()} the page shows no such run of slipped figures")
                say(f"settled {i['id']}: that run of slipped figures is gone")
            continue
        if i["found_by"] == "check:pin":
            if pin_live and (i.get("row"), i.get("col")) not in pin_keys[1]:
                nz = pin_keys[2].get((i.get("row"), i.get("col")))
                el.resolve(i["id"], "closes now", by, note=(f"at v{el.version()} the word the engines read there cannot be the printed figure: {_noise_say(nz)}" if nz else
                                                            f"at v{el.version()} a word at the slot confirms the value, or the pin changed"))
            continue
        if i["found_by"].startswith("check:") and (i.get("row"), i.get("col")) not in still:
            el.resolve(i["id"], "closes now", by, note=f"at v{el.version()} the arithmetic that raised this holds")
            say(f"settled {i['id']} on {i['row']}/{i['col']}: the relation closes now")
    # R132: a gap recorded on a total (a block over parts, one a line of which was settled as printed) whose sum closes now
    try:
        from . import aligned as _al
        _al._CELLS.clear()
        gone = _al.closing_totals(el)
        for i in el.open_issues():
            if i.get("found_by") in _al.GAP_FOUND.values() and (i.get("row"), i.get("col")) in gone and not held_by_restoring(now, i):
                el.resolve(i["id"], "closes now", by, note=f"at v{el.version()} the sum whose gap this recorded closes")
                say(f"settled {i['id']} on {i['row']}/{i['col']}: the sum closes now")
    except Exception:          # noqa: BLE001
        pass
    if not rels:
        say("no sum relations found in this table: nothing was checked")
    try:
        from . import cite as _cite
        kp = _cite.key_periods(el)
    except Exception:          # noqa: BLE001
        kp = []
    if kp:
        say(f"told, not refused: {len(kp)} keys lead to a note whose years fall in another column of the table, not this one (a key misread? "
            f"weigh what each note says against the column; dig-a key REF/ROW/COL --set … --seen … where the print shows another):")
        for p in kp[:12]:
            say(f"    {_cite.say_period(p)}")
        if len(kp) > 12:
            say(f"    … and {len(kp) - 12} more")
    say(f"{raised} issues raised. Reconcile first: dig-a reconcile {el.ref} proposes, from every reading and the sums, the cells they "
        "settle, each with what supports and what speaks against it, for you to accept; look (dig-a fix --seen, or confirm) only where "
        "it is contested or something seems off")


def _noise_say(c: dict) -> str:
    """An ocr_noise cell (R49) in words: only OCR noise in the slot, the word and why it cannot be the figure."""
    return f"only OCR noise there ({c.get('token')!r}: " + "; ".join(pin.NOISE_WHY.get(w, w) for w in c.get("noise") or []) + ")"


def _check_pin(el: Element, st: dict, by: str, say):
    """check:pin from the element's sidecar (dig-a pin). Returns ((raised, pin doubt cells, noise cells), live): live is false
    without a current sidecar, so doubts raised from an earlier pin are left alone."""
    side = pin.load(el, st)
    blank = [i for i in el.open_issues() if i.get("row") and i.get("col") and not (st["rows"].get(i["row"], {}).get(i["col"]) or "").strip()]
    for i in blank:
        say(f"    blank: {i['id']} ({i['found_by']}) sits on {el.ref}/{i['row']}/{i['col']}, which is empty: filed on the wrong row? '{i['reason'][:90]}'")
    if blank:
        say(f"blank cells carrying a doubt: {len(blank)}")
    if side is None:
        return (0, set(), {}), False
    if side["stale"]:
        say(f"pin: stale (the element changed since it was pinned): dig-a pin {el.ref} again; no pin doubts raised or closed")
        return (0, set(), {}), False
    raised, cells = 0, set()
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
    return (raised, cells, {(c["row"], c["col"]): c for c in side["cells"] if c["status"] == "ocr_noise"}), True


def _evidence(el: Element, st: dict, row: str, col: str, box, dpi: int = 300) -> dict | None:
    where = {"box": box, "how": "the box given"} if box else _where(el, st, row, col)
    if not where:
        return None
    # a name of this call's own: several agents fixing cells of one book at once took each other's crop (fao-crops-1952 c005, c006)
    tmp = pdf.render(lib.blob(el.ref.slug), el.ref.page, lib.cache_dir(el.ref.slug) / f"_evidence-{os.getpid()}-{uuid.uuid4().hex[:8]}.png",
                     dpi, where["box"])
    sha = lib.sha256_file(tmp)
    dest = el.dir / "evidence" / f"{sha[:16]}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(tmp, dest)
    return {"crop": f"evidence/{dest.name}", "crop_sha256": sha, "box": where["box"], "how": where["how"], "dpi": dpi}


def cmd_fix(a):
    ref = Ref.parse(a.ref).need("page", "element", "row", "col")
    el, by = Element(ref).must_exist(), lib.who(a.by)
    st = el.state()
    if ref.row not in st["rows"]:
        raise DigaError(f"{el.ref} has no row '{ref.row}'")
    reason = facts.short(a.reason, "--reason")
    # c006 (TDC): cells corrected in the same look (two coupled slips and the total they break), checked together
    also = {}
    for w in getattr(a, "with_", None) or []:
        m = re.fullmatch(r"(r\d+)/([^=\s]+)=(.*)", w.strip())
        if not m:
            raise DigaError(f"--with '{w}': give rNNN/COLUMN=VALUE (another cell of this table corrected in the same look)")
        r_, c_, v_ = m.group(1), m.group(2), m.group(3).strip()
        if r_ not in st["rows"] or c_ not in st["rows"][r_]:
            raise DigaError(f"--with '{w}': {el.ref} has no cell {r_}/{c_}")
        if (r_, c_) == (ref.row, ref.col) or (r_, c_) in also:
            raise DigaError(f"--with '{w}': {r_}/{c_} is given twice")
        if st["rows"][r_][c_] == v_:
            raise DigaError(f"--with '{w}': {r_}/{c_} already reads '{v_}'")
        also[(r_, c_)] = v_
    # c027: --seen is what the print shows at the cell named; each other cell of the look says its own (--seen-with), never the first's
    seen_at = {}
    for w in getattr(a, "seen_with", None) or []:
        m = re.fullmatch(r"(r\d+)/([^=\s]+)=(.*)", w.strip(), re.S)
        if not m or not m.group(3).strip():
            raise DigaError(f"--seen-with '{w}': give rNNN/COLUMN=WHAT IS PRINTED THERE (one for each --with cell)")
        if (m.group(1), m.group(2)) not in also:
            raise DigaError(f"--seen-with '{w}': {m.group(1)}/{m.group(2)} is not a --with cell of this fix")
        seen_at[(m.group(1), m.group(2))] = m.group(3).strip()
    lacking = [f"{r_}/{c_}" for (r_, c_) in also if (r_, c_) not in seen_at]
    if lacking:
        raise DigaError(f"--seen is what the print shows at {ref.row}/{ref.col} only; say what it shows at each other cell of the look: "
                         + " ".join(f"--seen-with \"{x}=…\"" for x in lacking) + " (c027: the first cell's --seen was recorded on every cell)")
    overrides = {(ref.row, ref.col): a.to, **also}
    # R114: what backs the correction, as fields, checked with the new figure in place before anything is written
    fact = facts.build(el, st, ref.row, ref.col, "held" if "?" in a.to else "corrected", a.to, facts.spec_of(a),
                       overrides=overrides)
    if fact:
        fact["printed"] = a.seen
    facts_also = {}
    for (r_, c_), v_ in also.items():          # each cell of the look gets the fact, checked with all of them in place
        f_ = facts.build(el, st, r_, c_, "held" if "?" in v_ else "corrected", v_, facts.spec_of(a), overrides=overrides)
        if f_:
            f_["printed"] = seen_at[(r_, c_)]
        facts_also[(r_, c_)] = f_
    from . import aligned
    for (r_, c_), v_, f_ in [((ref.row, ref.col), a.to, fact)] + [(rc, v_, facts_also[rc]) for rc, v_ in also.items()]:
        b_ = aligned.look_backing(el, st, r_, c_, v_, [x for x in (f_ or {}).get("evidence") or [] if x.get("kind") == "crop"])
        if b_ and b_["open"]:
            raise DigaError(aligned.look_refusal(el, r_, c_, b_, str(st["rows"][r_][c_])))
    crop_dpi = max([300] + [min(int(x.get("dpi") or 0), 2400) for f_ in [fact, *facts_also.values()] for x in (f_ or {}).get("evidence") or []
                            if x.get("kind") == "crop"])
    read_there = _read_where_held(el, st, ref.row, ref.col, a.to)        # (before the cell changes: the readings as they line up)
    open_before = {i["id"] for i in el.open_issues(ref.row, ref.col) if i.get("col") == ref.col}
    old_sums = [x for i in el.open_issues(ref.row, ref.col) if i.get("col") == ref.col for x in (i.get("settles") or [])
                if isinstance(x, dict) and x.get("kind") == "sum"]
    ev = el.correct(ref.row, ref.col, a.to, by, reason, a.seen, _evidence(el, st, ref.row, ref.col, _box(a), crop_dpi), a.expect, fact=fact)
    for (r_, c_), v_ in also.items():
        ev_ = el.correct(r_, c_, v_, by, reason, seen_at[(r_, c_)], None, st["rows"][r_][c_], fact=facts_also[(r_, c_)])
        say(f"{el.ref}/{r_}/{c_}: '{ev_['before']}' -> '{v_}' (in the same look)")
    if ev.get("marking_only"):        # c053: the value stands, its printed formatting is what changed
        say(f"{el.ref}/{ref.row}/{ref.col}: the value '{a.to}' stands; marked '{ev.get('marked_before') or '(none)'}' -> '{ev.get('marked') or '(none: printed plain)'}'  "
            f"(now v{el.version()})" + (f"   crop kept: {el.dir / ev['evidence']['crop']}" if ev.get("evidence") else ""))
        return
    say(f"{el.ref}/{ref.row}/{ref.col}: '{ev['before']}' -> '{a.to}'  (now v{el.version()})",
        f"  seen: {a.seen}" + (f"   crop kept: {el.dir / ev['evidence']['crop']}" if ev.get("evidence") else "   (no crop: place unknown; pass --box)"))
    if read_there:
        say(read_there)
    _say_resting(el, ref.row)
    if "?" not in a.to and open_before - {i["id"] for i in el.open_issues(ref.row, ref.col)}:
        # R132: the correction closed a doubt on the cell (a held digit put back as the print shows it): a sum through the cell that
        # still fails with what is printed keeps its record on its total
        _say_gaps(el, ref.row, ref.col, "corrected after a look", claims=old_sums)
    # R85: changed against what every reading of the page has, and no sum backs the change: the change stands, and a doubt says so
    over = explain.overruled(el, st, el.state(), ref.row, ref.col, ev["before"], a.to, numfmt.of(el.ref.slug, el.ref), lib.source(el.ref.slug).get("sum_tolerance")) if "?" not in a.to else None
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
        d0, d1 = re.sub(r"\D", "", str(ev["before"])), re.sub(r"\D", "", a.to)
        if d1 and d0 != d1 and (d0.endswith(d1) or d0.startswith(d1)):          # c026: the digits left out may be a key run into the figure
            k_ = d0[:len(d0) - len(d1)] if d0.endswith(d1) else d0[len(d1):]
            say(f"  if '{k_}' is a footnote key printed beside the figure, set it apart (dig-a key {el.ref}/{ref.row}/{ref.col} --set \"{k_})\" "
                f"--seen …) before the fix: a key set apart and its figure keep every digit the readings read, and no doubt is raised")


def _read_where_held(el: Element, st: dict, row: str, col: str, held: str) -> str | None:
    """R132, at the moment a digit is held ('9?1'): what the readings of the cell read at that place, said then. Held says the print
    shows no digit there; where readings read one, a sum will not give another by itself (settles.not_against_print)."""
    if "?" not in str(held):
        return None
    try:
        from . import aligned
        got = aligned.at_place(held, None, aligned.readings_of(el, st, row, col))
    except Exception:          # noqa: BLE001
        return None
    if not got or not got["other"]:
        return None
    ps = settles_mod.print_says(el, {**st, "rows": {**st["rows"], row: {**st["rows"][row], col: held}}}, row, col, None) or got
    rec = ps.get("on_record")
    back = settles_mod.put_back(held, ps)
    return (f"  note: the readings of this cell read a digit where '{held}' holds one ({settles_mod._who_reads(got['other'])}). Held "
            "says the print shows no digit there. "
            + (f"{rec} is on record ({ps['families'][rec]}): if you see it on the crop, the cell is {back} (dig-a fix {el.ref}/{row}/{col} "
               f"--to {back} --seen \"…\"); if the place cannot be told, the cell keeps its ? with {back} to use (dig-a decide … --use "
               f"{back} --settled-by read: --crop \"DPI:[k]=? what is there\"). A sum gives another digit there only with a look that "
               "names it on a crop (--crop \"DPI:[k]=d what the crop shows\"): \"cannot tell\" does not undo a digit on record"
               if rec is not None else
               "No digit is on record there (no two families of readers agree on one; the table's own figure is the family it came "
               "from): a "
               "sum may give the digit with a look recorded with its claim, one that names it on a crop (--crop \"DPI:[k]=d what the "
               f"crop shows\") or one that says it cannot be told at {settles_mod.untold_dpi(el.ref.slug, el.ref.page)} dpi or more "
               "(--crop \"DPI:[k]=? what is there\")"))


def _say_resting(el: Element, row: str) -> None:
    """R132: a relation or a claim recorded on another part of the book that names this line (a sum over pages, a figure said the same
    there) is checked again now that the line changed, and said: it is kept on both ends."""
    try:
        from . import across, settles
        recs = [x for x in across.resting(el.ref.slug).get(f"p{el.ref.page}/{el.ref.element}", []) if row in x["rows"]]
    except Exception:          # noqa: BLE001
        return
    for x in recs[:6]:
        try:
            e_ = Element(Ref.parse(x["ref"]))
            st_ = e_.state()
            i_ = st_["issues"].get(x["issue"]) or {}
            if x["kind"] == "claim":
                ok = all(settles.holds(e_, st_, x["row"], x["col"], str(i_.get("use")), s) for s in i_.get("settles") or [])
            else:
                facts.relation(e_, st_, x["expr"], (x["row"], x["col"]))
                ok = True
        except DigaError:
            ok = False
        except Exception:          # noqa: BLE001
            continue
        say(f"  {x['ref']}/{x['row']}/{x['col']} {x['issue']} rests on this line ({x['kind']}: {x['expr'][:90]}): "
            + ("it still holds" if ok else f"it NO LONGER HOLDS with this figure: look at both (dig-a readings {x['ref']} --rows {x['row']})"))


def cmd_hold(a):
    """An illegible figure in one call: fix the cell to the held form (with ?), keep a doubt open on it, and say what to use meanwhile."""
    ref = Ref.parse(a.ref).need("page", "element", "row", "col")
    spec = facts.spec_of(a)
    if not (a.decision or spec):
        raise DigaError(f"say what you decided: the fields (R114: {facts.HOW}) and/or --decision \"a few words\"")
    facts.short(a.decision, "--decision")
    facts.short(a.reason, "--reason")
    reason = a.reason or a.decision or "held: the print does not show every digit"
    why, evidence = _codes_of(a)          # R45: both are required for a held digit; refused before anything is written
    from . import guide as G
    h_ = G.elsewhere_hint(getattr(a, "to", None) or "?", getattr(a, "settled_by", None))
    if h_ and G.in_run():
        print(h_, file=sys.stderr)
    if not why or not evidence:
        raise DigaError(f"a held digit says why it is held (--why) and what --use rests on (--evidence; 'no-support' when nothing does). "
                         f"--why: {reasons.listing('why')}. --evidence: {reasons.listing('evidence')}")
    el = Element(ref).must_exist()
    _cites_of(el, a)          # R52: a bad --cites target is refused before anything is written
    _waits_of(el, a)          # R110: and a bad --waits-on place
    if set(why or []) & {"edge-cut", "binding", "damaged"}:          # R129.5: a loss across a column or region is said once
        from . import limits as LM
        if not LM.on_cell(ref.slug, ref.page, ref.col):
            print(f"hint: if the scan loses this across a column or a region (a gutter, a torn corner), state it once: dig-a limit "
                  f"{ref.slug} --pages … --column {ref.col} --why {sorted(set(why) & {'edge-cut', 'binding', 'damaged'})[0]} --what … --seen …, "
                  f"then hold its cells in one call (--forms): they are asked of nobody", file=sys.stderr)
    st_h = el.state()
    now = st_h["rows"].get(ref.row, {}).get(ref.col)
    if a.to is None and not (now and "?" in now):
        raise DigaError(f"{el.ref}/{ref.row}/{ref.col} reads '{now}': give --to with the held form, e.g. \"7?6\"")
    # R122 (judge cfaa): a value a person read at the print is not replaced in silence. The decision this hold ends with is checked
    # against it here, against the cell as the hold would leave it, before the fix or the flag writes anything
    from .element import refuse_over_person
    if ref.row in st_h["rows"]:
        after = {**st_h, "rows": {**st_h["rows"], ref.row: {**st_h["rows"][ref.row], **({ref.col: a.to} if a.to is not None else {})}}}
        for i in el.open_issues(ref.row, ref.col):
            if i.get("col") == ref.col:
                refuse_over_person(el, after, i, a.use)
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
            raise DigaError(f"{a.csv} has a row '{rid}' that {el.ref} does not: rows cannot be added by amend (import and adopt instead)")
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
            raise DigaError(f"--by-words needs the page's words and a pin of {el.ref}: dig-a pin {el.ref}")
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
        raise DigaError(f"{el.ref} has no column {a.col}: {', '.join(ids)}")
    if a.col == ids[0]:
        raise DigaError(f"{a.col} is the label column")
    by = lib.who(a.by)
    if a.keep_as_one:
        if not a.reason:
            raise DigaError("--keep-as-one needs --reason: why these cells are one printed column (what the page shows)")
        el._append("keep_column", by, col=a.col, reason=a.reason, seen=a.seen)
        say(f"{el.ref}: column {a.col} kept as one printed column ({a.reason}); checks raise no merged-column doubt on it")
        return
    if not a.seen:
        raise DigaError("--seen: what the page shows (e.g. 'three columns of figures under P.P., no rules between them')")
    if a.moved_to:
        other = Element(Ref.parse(a.moved_to).need("page", "element"))
        if not other.exists():
            raise DigaError(f"{a.moved_to} does not exist: read the block as its own element first (dig-a read … --box …, or import --lines)")
        before = {r: c.get(a.col) for r, c in st["rows"].items() if c.get(a.col)}
        el._append("split_column", by, col=a.col, into=[], cells={}, before=before, moved_to=a.moved_to, seen=a.seen,
                   reason=a.reason or f"printed as a block of its own, held by {a.moved_to}")
        say(f"{el.ref}: column {a.col} leaves this table ({len(before)} cells): it is held by {a.moved_to}; now v{el.version()}")
        return
    new = [x.strip() for x in (a.into or "").split(",") if x.strip()]
    if len(new) < 2 or len(set(new)) != len(new):
        raise DigaError("--into a,b,c: two or more new column ids, all different")
    clash = [n for n in new if n in ids and n != a.col]
    if clash:
        raise DigaError(f"{el.ref} has columns {', '.join(clash)} already")
    names = [x.strip() for x in a.names.split(",")] if a.names else new
    if len(names) != len(new):
        raise DigaError(f"--names gives {len(names)} names for {len(new)} columns")
    cells, bad = split_cells(el, st, a.col, len(new), by_words=a.by_words, short=a.short)
    if bad:
        raise DigaError(f"{len(bad)} lines cannot be set out in {len(new)} columns; nothing written:\n  " + "\n  ".join(bad[:20]))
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
            raise DigaError("--map takes old=new,old=new")
    elif a.old and a.new:
        pairs = [(a.old, a.new)]
    else:
        raise DigaError("rename-column REF OLD NEW, or REF --map old=new,old=new")
    ids = [c["id"] for c in el.state()["columns"]]
    after = list(ids)
    for old, new in pairs:      # checked as a whole so a bad pair leaves nothing half done
        if old not in after:
            raise DigaError(f"{el.ref} has no column {old}: {', '.join(ids)}")
        if new == old:
            raise DigaError(f"{old} is renamed to itself: nothing to do (a slip in the map? {a.map or ''})".strip())
        if new in after and new != old:
            raise DigaError(f"{el.ref} has a column {new} already")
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
        raise DigaError(f"{el.ref} has no row {ref.row}")
    rows = [ref.row]
    if a.through:           # a run of rows in one call (Mulhall: a fragment of 12 rows took 12 calls)
        if a.through not in st["rows"] or ids.index(a.through) < ids.index(ref.row):
            raise DigaError(f"--through takes a row of {el.ref} at or after {ref.row}")
        rows = ids[ids.index(ref.row):ids.index(a.through) + 1]
    for r in rows:
        el._append("drop", lib.who(a.by), row=r, before=st["rows"][r], reason=a.reason, seen=a.seen)
        for i in el.open_issues(r):
            el.resolve(i["id"], "superseded", lib.who(a.by), note=f"row {r} dropped: {a.reason}")
    say(f"{ref}: {len(rows)} row{'s' if len(rows) > 1 else ''} dropped ({a.reason}); now v{el.version()}")


def cmd_confirm(a):
    from . import guide as G
    prop = G.proposal(a.propose, "outcome") if a.outcome == "other" else None
    if a.propose and a.outcome != "other":
        raise DigaError("--propose goes with --outcome other (an outcome the list lacks)")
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
        span = set(argforms.expand_rows(a.rows, list(el.state()["rows"])))
        issues = [i for i in el.open_issues() if i.get("row") in span]
        kept = [i for i in issues if i.get("decision")]      # a held digit or a decided doubt waits for a person: not settled in bulk
        issues = [i for i in issues if not i.get("decision")]
        if kept:
            say(f"  left open ({len(kept)} with a decision, e.g. held '?' digits): {', '.join(i['id'] for i in kept)}; settle one with --issue")
    from .element import is_person
    person = [i for i in issues if is_person(i.get("settles"))]
    if person:
        p = next(s for s in person[0]["settles"] if s.get("kind") == "person")
        cell = f"{el.ref}/{person[0].get('row')}/{person[0].get('col')}"
        if a.issue or a.outcome != "misprint kept":
            raise DigaError(f"R122: {person[0]['id']} on {cell} is {p.get('by')}'s reading of the print ({str(p.get('at') or '')[:10]}, "
                             f"'{person[0].get('use')}'): settling it would undo that reading, and it stays. A misprint the line's arithmetic "
                             f"shows is kept beside it: dig-a confirm {cell} --outcome 'misprint kept' --why … --seen … --crop DPI:WHAT "
                             f"--relation '…' (no --issue); the print shows another figure: dig-a flag {cell} --why other --reason \"…\"")
        issues = [i for i in issues if not is_person(i.get("settles"))]
        say(f"  {', '.join(i['id'] for i in person)} stays open: {p.get('by')}'s reading of the print restores the cell (R122); "
            "the misprint is recorded beside it")
    if issues and getattr(a, "no_doubt", False):
        # --no-doubt records a look at a figure no doubt is open on; it never settles one (a flag left open for a person stays open)
        raise DigaError(f"--no-doubt records a look at a figure no doubt is open on; {len(issues)} open on {ref}: "
                         + "; ".join(f"{i['id']} ({i['found_by']}{': ' + str(i.get('reason'))[:60] if i.get('reason') else ''})" for i in issues[:6])
                         + ". To settle one, name it without --no-doubt: dig-a confirm " + f"{ref} --issue {issues[0]['id']} --outcome … --seen …"
                         + " (a flag you left for a person stays open)")
    if not issues and a.outcome == "misprint kept" and ref.row and ref.col:
        # a misprint found without a doubt being raised first: record both, so it shows in the cell's history
        if not getattr(a, "why", None):
            raise DigaError(f"a misprint kept says what kind with --why (R45; 'misprint' alone when nothing more fits): {reasons.listing('why')}")
        held = el.same_doubt(ref.row, ref.col, "reader")
        if held:
            raise DigaError(_doubt_on_record(el, ref, held, a.outcome))
        issues = [el.issue(ref.row, ref.col, a.note or "the book misprints this figure", by, found_by="reader", why=reasons.parse("why", a.why), cites=cites)]
    if not issues and a.outcome == "as printed" and ref.row and ref.col and not a.issue and not a.rows and not getattr(a, "no_doubt", False):
        # said outright, so that a doubt meant on a row whose id moved (an import, an adopt) is not answered on the wrong cell
        raise DigaError(f"no open issue on {ref}" + ("; open on this element: " + "; ".join(f"{i['id']} on {i.get('row')}/{i.get('col')}" for i in el.open_issues()[:12]) + " (name one with --issue)" if el.open_issues() else "")
                         + ". To record that this figure, which has no doubt, was checked against the print: add --no-doubt")
    if not issues and a.outcome == "as printed" and ref.row and ref.col and not a.issue and not a.rows:
        # c010: a figure with no doubt checked against the print (one the OCR reads otherwise): the check is recorded, no doubt is made up
        why, evidence = _codes_of(a)
        if "other" in why + evidence and not a.note:
            raise DigaError("--why/--evidence other needs --note saying it")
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
    if not issues and getattr(a, "no_doubt", False) and a.outcome != "as printed":
        raise DigaError(f"--no-doubt records that a figure with no doubt was checked against the print and stands as printed; "
                         f"--outcome '{a.outcome}' answers a doubt, and none is open on {ref}. The figure stands: drop --outcome. "
                         f"The print differs: dig-a fix {ref} --to \"…\" --seen \"…\" --reason …; a misprint kept: --outcome \"misprint kept\" "
                         f"--why …, without --no-doubt")
    if not issues:
        opn = el.open_issues()
        near = "; ".join(f"{i['id']} on {i.get('row')}/{i.get('col')} ({i['found_by']})" for i in opn[:12])
        raise DigaError(f"no open issue on {ref}" + (f". Open on this element ({len(opn)}), settle one by id with --issue: {near}"
                         + (" …" if len(opn) > 12 else "") + ". Row ids move when an element is re-imported or adopted." if opn else
                         ": the element has none open"))
    why, evidence = _codes_of(a)
    if a.outcome == "misprint kept" and not why and any(not i.get("why") for i in issues):
        raise DigaError(f"a misprint kept says what kind with --why (R45; 'misprint' alone when nothing more fits): {reasons.listing('why')}")
    if "other" in why + evidence and not a.note:
        raise DigaError("--why/--evidence other needs --note saying it")
    spec, st = facts.spec_of(a), el.state()
    made = {i["id"]: facts.build(el, st, i.get("row"), i.get("col"), "kept", (st["rows"].get(i.get("row")) or {}).get(i.get("col"))
                                 if i.get("row") and i.get("col") else None, spec) for i in issues}      # R114: all checked before any is written
    for i in issues:
        from .element import held_by_restoring
        was = held_by_restoring(st, i)          # the doubt carried the cell's restoration (R82): closing it leaves the cell held
        el.resolve(i["id"], a.outcome, by, note=a.note, seen=a.seen, why=why, evidence=evidence, cites=cites, fact=made[i["id"]],
                   proposed=prop)
        say(f"settled {i['id']} on {ref}: {a.outcome} — the value stands   [seen: {a.seen}]" + (f"   cites: {_cites_say(cites)}" if cites else ""))
        if was:
            print(f"[dig-a: {i['id']} carried the value to use {i.get('use')} with a claim dig-a checked: the cell was restored from "
                  f"evidence and asked of nobody. Settled '{a.outcome}', the cell is held again ({i.get('value')}) and goes to a person]",
                  file=sys.stderr)
        if i.get("row") and i.get("col") and (was or "?" in str((st["rows"].get(i["row"]) or {}).get(i["col"]) or "")):
            _tell_evidence(el, i["row"], i["col"])
        elif i.get("row") and i.get("col"):
            _say_gaps(el, i["row"], i["col"], f"settled {a.outcome}")


def _doubt_on_record(el: Element, ref, iss: dict, outcome: str) -> str:
    cell = f"{el.ref}/{iss.get('row')}/{iss.get('col')}" if iss.get("col") else f"{el.ref}/{iss.get('row')}" if iss.get("row") else str(el.ref)
    fields = "--why … --seen … --crop DPI:WHAT --relation '…'" if outcome == "misprint kept" else "--seen …"
    if iss["open"]:
        return (f"{iss['id']} is open on {cell} ({iss.get('found_by')}: {str(iss.get('reason') or '')[:80]}): the same doubt is not "
                f"raised twice; settle that one: dig-a confirm {cell} --issue {iss['id']} --outcome '{outcome}' {fields}")
    last = (iss.get("settlements") or [{}])[-1]
    if iss.get("outcome") == outcome == "misprint kept":
        head = f"{iss['id']} on {cell} is kept as a misprint already ({last.get('by') or '?'}, {str(last.get('at') or '')[:10]})"
    else:
        head = (f"{iss['id']} on {cell} was settled '{iss.get('outcome')}' by {last.get('by') or '?'} ({str(last.get('at') or '')[:10]}) "
                f"on the figure the cell holds now ('{iss.get('value')}'): a doubt settled on the same figure is not raised again")
    return (f"R52: {head}. Settle it again, saying why the understanding changed; the earlier settlement stays in its history: "
            f"dig-a confirm {cell} --issue {iss['id']} --resettle --note \"…\" --outcome '{outcome}' {fields}")


def _say_gaps(el: Element, row: str, col: str, how: str, value: str | None = None, claims: list | None = None) -> None:
    """R132: a doubt on a cell was closed with its figure kept. A sum dig-a believes through the cell (on its part or over parts)
    that still does not close is said in the same breath, and its total keeps or gets the doubt that names the gap: one per sum,
    none where the gap is on record (aligned.keep_gaps). The 20261126 triage closed 20 cells as printed in 11 blocks that do not
    close; three of those gaps were then recorded nowhere (tabgencom p78/exp, p80/imp, p84/exp)."""
    from . import aligned
    try:
        lines_ = aligned.keep_gaps(el, row, col, "dig-a", how, value=value, claims=claims)
    except Exception as e:          # noqa: BLE001  (the doubt is settled whatever the sums say; said, not fatal)
        say(f"  (the sums through {row}/{col} could not be checked after this: {type(e).__name__}: {e})")
        return
    for line in lines_:
        say("  " + line)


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
        raise DigaError("--resettle settles one closed doubt again: name it with --issue" + (
            f" ({', '.join(i['id'] + ' ' + str(i.get('outcome')) for i in closed[:8])})" if closed else ""))
    if not a.note:
        raise DigaError("--resettle needs --note: why the understanding changed (what the print says, e.g. the footnote)")
    why, evidence = _codes_of(a)
    if "other" in why + evidence and not a.note:
        raise DigaError("--why/--evidence other needs --note saying it")
    if a.outcome == "misprint kept" and not why and not (el.state()["issues"].get(a.issue) or {}).get("why"):
        raise DigaError(f"a misprint kept says what kind with --why (R45): {reasons.listing('why')}")
    st = el.state()
    iss = st["issues"].get(a.issue) or {}
    fact = facts.build(el, st, iss.get("row"), iss.get("col"), "kept", (st["rows"].get(iss.get("row")) or {}).get(iss.get("col"))
                       if iss.get("row") and iss.get("col") else None, facts.spec_of(a))
    ev = el.resettle(a.issue, a.outcome, by, a.note, seen=a.seen, why=why, evidence=evidence, cites=cites, fact=fact)
    say(f"resettled {a.issue} on {el.ref}: {(ev.get('before') or {}).get('outcome')} -> {a.outcome}   [seen: {a.seen}]"
        + (f"   cites: {_cites_say(cites)}" if cites else "") + "  (the earlier settlement stays in the history)")


def cmd_decide(a):
    """A working decision on an open doubt: what to use until someone looks, and why. The printed
    value stays in the content; the doubt stays open, for a person unless a checked claim settles it; exports can carry both."""
    ref = Ref.parse(a.ref).need("page", "element")
    el, by = Element(ref).must_exist(), lib.who(a.by)
    spec = facts.spec_of(a)
    if not (a.decision or spec or getattr(a, "settled_by", None)):
        raise DigaError(f"say what you decided: the fields (R114: {facts.HOW}) and/or --decision \"a few words\"")
    a.decision = facts.short(a.decision, "--decision")
    if ref.row and ref.col:
        from . import guide as G
        h_ = G.elsewhere_hint((el.state()["rows"].get(ref.row) or {}).get(ref.col), getattr(a, "settled_by", None))
        if h_ and G.in_run():
            print(h_, file=sys.stderr)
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
        raise DigaError(f"no doubt was ever raised on {ref}: a decision is on a cell (REF/rNNN/col) or on a doubt (--issue); "
                         "on a whole line raise one first (dig-a flag)")
    why, evidence = _codes_of(a)
    if not why and (any(not i.get("why") for i in issues) or not issues):
        raise DigaError(f"missing: --why (R45, why the print is as it is: {reasons.listing('why')}); needed when the doubt has no reason code yet"
                         + (f" ({ref} has no open doubt of its own: the decision raises one, and says why)" if raise_own else ""))
    if a.use is not None and not evidence and (any(not i.get("evidence") for i in issues) or not issues):
        raise DigaError(f"missing: --evidence (R45, what --use rests on; 'no-support' when nothing does: {reasons.listing('evidence')}); needed when "
                         "--use is given on a doubt that says nothing of what it rests on")
    cites = _cites_of(el, a)
    ws = _waits_of(el, a)
    if ws and getattr(a, "settled_by", None):
        raise DigaError("--waits-on with --settled-by: what the claim settles waits on nothing; a doubt waits only while it is open "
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
        if printed_f and "?" in printed_f and settles_mod.fits_print(printed_f, str(val), numfmt.of(el.ref.slug, el.ref)):
            return "settled"
        return "suggested"
    fact = facts.build(el, st_f, frow, fcol, act_of(None), a.use if a.use is not None else printed_f, spec, uses=a.use is not None)
    if raise_own and not a.decision:
        a.decision = facts.say(fact)[:600]
    if raise_own:
        if ref.row not in el.state()["rows"]:
            raise DigaError(f"{el.ref} has no row {ref.row}")
        _can_raise_for_claims(el, ref.row, ref.col)
        iss = el.issue(ref.row, ref.col, a.decision, by, found_by="decide", why=why, evidence=evidence, cites=cites)
        if iss is None:
            raise DigaError(f"{ref}: that doubt is already open")
        line = [i for i in el.open_issues(ref.row) if i.get("col") is None]
        say(f"{iss['id']} on {ref}: raised by this decision (the cell had no doubt of its own"
            + (f"; the line's own doubt {', '.join(i['id'] for i in line)} is left as it is" if line else "") + ")")
        issues = [el.state()["issues"][iss["id"]]]
    claims, also = [], []
    if getattr(a, "with_", None) and not getattr(a, "settled_by", None):
        raise DigaError("--with restores cells together under a sum: claim: give it with --settled-by sum:TOTAL=PART+PART+…")
    if getattr(a, "settled_by", None):          # R82: what other print settles is checked here, and is then no question for a person
        from . import settles
        if a.use is None or not ref.row or not ref.col:
            raise DigaError("--settled-by goes with --use on one cell (REF/rNNN/col): the value the evidence leaves")
        st0 = el.state()
        together = {}                               # cells restored together with this one: {full name: (element, row, col, value)}
        for w in getattr(a, "with_", None) or []:
            cref, eq, val = str(w).partition("=")
            if not eq or not val.strip():
                raise DigaError(f"--with '{w}': give CELL=VALUE, the cell (rNNN/col or pN/part/rNNN/col) and its value to use")
            e_, _s, r_, c_, _t = settles._cell(el, st0, cref.strip())
            together[f"{e_.ref}/{r_}/{c_}"] = (e_, r_, c_, val.strip(), cref.strip())
        named = {c: settles.sum_cells(el, st0, c) for c in a.settled_by}
        # with the cells a named cell takes along: the other column of a quantity printed over two columns (numbers.sub_units)
        inside = {c: settles.sum_cells(el, st0, c, taken=True) for c in a.settled_by}
        for k, (_e, _r, _c, _v, cref) in together.items():
            if not any(k in n for n in inside.values()):
                raise DigaError(f"--with {cref}: the cell is in no sum: claim given; cells restored together are cells of a sum")
        crops = [facts._crop(x, n_ + 1) for n_, x in enumerate((spec or {}).get("crop") or [])]      # looks of this very call
        claims = [settles.check(el, st0, ref.row, ref.col, a.use, c,
                                together={t[4]: t[3] for k, t in together.items() if k in inside[c]} or None, seen=crops) for c in a.settled_by]
        # each cell restored together: its own doubts decided with the same sums, each checked from that cell (nothing written before all hold)
        abs_ = lambda full: full.split("/", 1)[1]
        me = f"{el.ref}/{ref.row}/{ref.col}"
        also = []
        for k, (e_, r_, c_, val, cref) in together.items():
            st_ = e_.state()
            its = [i for i in st_["issues"].values() if i["open"] and i.get("row") == r_ and i.get("col") == c_]
            if not its and (not why or not evidence):
                raise DigaError(f"--with {cref}: no open doubt on that cell: the decision raises it, so give --why and --evidence (R45)")
            if not why and any(not i.get("why") for i in its):
                raise DigaError(f"--with {cref}: its doubt has no reason code yet: say why with --why (R45)")
            if not evidence and any(not i.get("evidence") for i in its):
                raise DigaError(f"--with {cref}: say what its value rests on with --evidence (R45)")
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
    auto = not a.decision
    if not a.decision:            # the fields say it: the words are dig-a's (exports and the review page read them)
        a.decision = facts.say(fact)[:600] if fact else "; ".join(settles_mod.say(c) for c in claims)[:600]
    old_sums = [x for i in issues for x in (i.get("settles") or []) if isinstance(x, dict) and x.get("kind") == "sum"]      # (for the gap they leave)
    for i in issues:
        el.decide(i["id"], a.decision, by, a.use, why=why, evidence=evidence, cites=cites, settles=claims or None, fact=fact)
        say(f"{i['id']} on {ref}: decided meanwhile — {a.decision}" + (f"   [use: {a.use}]" if a.use else "")
            + (f"   ({settles.stated(claims)}, recorded with what was tried: " + "; ".join(settles.say(c) for c in claims)
               + "; not a question for a person)" if claims and settles.stated(claims) else
               "   (settled by evidence, checked: " + "; ".join(settles.say(c) for c in claims) + "; not a question for a person)" if claims
               else "   (still open for a person: dig-a review)"))
        if fact:
            say(f"  fact: {facts.say(fact)}")
    _record_waits(el, [i["id"] for i in issues if i.get("open", True)], ws, by, a, a.decision)
    if cell and not claims:         # R132: left for a person: what arithmetic and the other places of the book say, at once
        _tell_evidence(el, ref.row, ref.col, issues[0]["id"] if issues else None)
    if cell and not claims and printed_f and "?" not in printed_f and (a.use is None or str(a.use) == printed_f):
        _say_gaps(el, ref.row, ref.col, "decided kept")       # the figure is kept: a sum through it that fails keeps its record
    if cell and any(isinstance(c, dict) and c.get("kind") == "read" for c in claims):
        # the place cannot be told and the digit on record is its value to use (read:): a sum that fails with it keeps its record
        _say_gaps(el, ref.row, ref.col, "decided with what is read to use, the place not told", value=str(a.use), claims=old_sums)
    for e_, its, val, mine, cref, _r, _c in also:
        said_also = a.decision
        if auto:                  # judge 1725: dig-a's words for a cell restored together name that cell's own value, not the
            try:                  # first cell's (tabgencom p119/imp r003 droits: use 4, decided "settled 47")
                said_also = facts.say(facts.build(e_, e_.state(), _r, _c, "settled", val, None, claims=mine, uses=True))[:600]
            except Exception:     # noqa: BLE001
                said_also = (f"settled {val}: " + "; ".join(settles.say(c) for c in mine))[:600]
        for i in its:
            e_.decide(i["id"], said_also, by, val, why=why, evidence=evidence, cites=cites, settles=mine)
            say(f"{i['id']} on {e_.ref}/{i['row']}/{i['col']}: restored together — {said_also}   [use: {val}]   (settled by evidence, checked: "
                + "; ".join(settles.say(c) for c in mine) + "; not a question for a person)")


def _can_raise_for_claims(el: Element, row: str, col: str) -> None:
    """Refuse, before anything is written, a restoration whose cell had a doubt raised by a decision settled as it stands (as printed,
    not an error, misprint kept) with the same value: Element.issue would not raise it again."""
    st = el.state()
    value = (st["rows"].get(row) or {}).get(col)
    for i in st["issues"].values():
        if (not i["open"] and i.get("row") == row and i.get("col") == col and i.get("found_by") == "decide"
                and i.get("outcome") in ("as printed", "not an error", "misprint kept") and i.get("value") == value):
            raise DigaError(f"{el.ref}/{row}/{col}: {i['id']} was settled '{i['outcome']}' with the value as it stands; settle it "
                             f"again (dig-a confirm --issue {i['id']} --resettle) or flag the cell with what changed")


def _raise_for_claims(el: Element, row: str, col: str, claims: list, by: str, why, evidence, cites) -> dict:
    """The cell's own doubt, raised by a decision that restores it (decide --settled-by on a cell with no open doubt of its own):
    the print does not show the figure, and the claims dig-a checked say what does."""
    from . import settles
    iss = el.issue(row, col, "the print does not show this figure in full; " + (settles.stated(claims) or "restored from evidence") + ": "
                   + "; ".join(settles.say(c) for c in claims),
                   by, found_by="decide", why=why, evidence=evidence, cites=cites)
    if iss is None:         # the same doubt was settled before with the value as it stands (_can_raise_for_claims refuses it first)
        raise DigaError(f"{el.ref}/{row}/{col}: this doubt was settled before with the value as it stands; settle it again "
                         f"(dig-a confirm --resettle) or flag the cell with what changed")
    say(f"{iss['id']} on {el.ref}/{row}/{col}: raised by this decision (the cell had no open doubt of its own)")
    return el.state()["issues"][iss["id"]]


def cmd_retire(a):
    """Take an element out of use (a trial reading, an element made by mistake). Nothing is deleted: its log stays,
    and every listing, check and export skips it."""
    ref = Ref.parse(a.ref)
    if not getattr(a, "dry_run", False) and not (a.reason or "").strip():
        raise DigaError("--reason \"why it goes out of use\" (or --dry-run: what would go with it, nothing done)")
    if a.reading:
        el = Element(ref).must_exist()
        rd = el.reading(a.reading)
        if rd["id"] == el.state()["base"]:
            raise DigaError(f"{a.reading} is the base of {el.ref}: adopt another reading first")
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
            raise DigaError(f"{ref.element} is a reading of {owners[0].ref}, not an element: dig-a retire {owners[0].ref} --reading {ref.element} --reason …")
    if ref.row or ref.version is not None:
        raise DigaError(f"retire takes a whole element (slug/pN/name), not '{a.ref}'. A reading is never retired: "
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
        raise DigaError(f"{el.ref} has no column {col}")
    if a.no or a.stands_for is not None or a.reset:
        if sum(map(bool, (a.no, a.stands_for is not None, a.reset))) != 1:
            raise DigaError("one of --not, --stands-for VALUE, --reset")
        if a.stands_for is not None and not (ref.row and ref.col):
            raise DigaError("--stands-for names one cell (REF/ROW/COL): a column or a table has no single value")
        if not a.reset and not a.seen:
            raise DigaError("--seen: what is literally printed there, and what shows that it is not a repeat mark (or what it stands for)")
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
        how = ("means nothing in this book's figures (source.json figure_marks): left as printed" if x.get("nothing") else
               f"said by {x['said']}: stands for '{x['value']}'" if x.get("said") else
               f"'{x['value']}'" + (f" (read against {x['from']})" if x.get("part") else f" (as {x['from']})") if x["from"] else
               f"'{x['value']}' (as {x['far']}, where the table goes on from: {x['how']})" if x.get("far") else
               "written as a word in a column of figures: no value read, left as printed" if x.get("under") == "figures" else
               "written as a word under a figure: not read as that figure, left as printed" if x.get("under") else
               "NOT SETTLED: " + " or ".join(repr(e) for e in x["either"]) if x.get("either") else "nothing it can be read against here: left as printed")
        say(f"  {r}/{c}  '{printed}'  ->  {how}")
    n = sum(1 for x in rep.values() if x["value"] is None)
    say(f"{len(rep)} cells with a repeat mark, {n} not settled. A mark that is not one (inches, a sign of this table): dig-a repeat {el.ref}/ROW/COL --not --seen \"…\" "
        f"(or --col COL, or the whole table); one that stands for another value: --stands-for VALUE --seen \"…\"")


def cmd_key(a):
    """Correct a footnote key the reader set aside beside a figure: set another key, or remove one it imagined."""
    if getattr(a, "respell", None):
        return key_respell(a)
    ref = Ref.parse(a.ref).need("page", "element", "row", "col")
    el = Element(ref).must_exist()
    before = el.keys().get((ref.row, ref.col))
    key = None if a.remove else printed.as_markup(a.set or "")
    el._append("key", lib.who(a.by), row=ref.row, col=ref.col, key=key, before=before, seen=a.seen)
    say(f"{ref}: key {before!r} -> {key!r}   (seen: {a.seen})")
    conv = printed.convention(ref.slug)
    off = printed.off_convention(printed.read("", key), conv) if key else ()
    if off:
        say(f"  the book prints its keys {printed.form_name(*conv)} (dig-a fact {ref.slug}): '{key}' is written otherwise; if the print "
            f"shows it so here, keep it")
    for iid, other in written_otherwise(el, ref.row, ref.col):
        say(f"  {iid} closes: '{other}' is this cell's print with its key written otherwise")
    if key:
        from . import cite as _cite
        for p in _cite.key_periods(el, only={(ref.row, ref.col)}):
            say(f"  told, not refused: {_cite.say_period(p)}: is it the key printed here? weigh what each note says against the column")


def key_respell(a):
    ref = Ref.parse(a.ref).need("page", "element")
    el = Element(Ref(ref.slug, ref.page, ref.element)).must_exist()
    form = printed.parse_form(a.respell)
    if not form:
        raise DigaError(f"--respell: one of {', '.join(repr(n) for n in printed.FORM_NAMES)}, the form a look at this table's print shows")
    st, fmt, by = el.state(), numfmt.of(ref.slug, el.ref), lib.who(a.by)
    rows = [ref.row] if ref.row else list(st["rows"])
    keys, n_key, n_text, left = el.keys(st), 0, 0, []
    only = None
    if getattr(a, "as_read", False):
        if printed.convention(ref.slug) != form:
            raise DigaError(f"--as-read respells only to the book's recorded key form, and {ref.slug} records "
                             + (f"'{printed.form_name(*printed.convention(ref.slug))}'" if printed.convention(ref.slug) else "none")
                             + f": record it after a look (dig-a fact {ref.slug} keys \"{a.respell}\" --basis \"pages, crop\"), or look at "
                               f"this table and respell it without --as-read")
        from . import refresh as R_
        only = {tuple(x["cell"].split("/")) for x in R_.key_forms(el, st)["as_read"]}
    for row in rows:
        for col, v in (st["rows"].get(row) or {}).items():
            if (ref.col and col != ref.col) or (only is not None and (row, col) not in only):
                continue
            k = keys.get((row, col))
            if k:
                new = printed.respell(k, form)
                if new is None:
                    left.append(f"{row}/{col} key '{k}'")
                elif new != k:
                    el._append("key", by, row=row, col=col, key=new, before=k, seen=a.seen, respelled=printed.form_name(*form))
                    n_key += 1
            if v and printed.read(v, fmt=fmt).keys:
                new = printed.respell_text(v, form, fmt)
                if new is not None:
                    el.correct(row, col, new, by, f"the key respelled as printed: {printed.form_name(*form)}", a.seen)
                    n_text += 1
                elif printed.off_convention(printed.read(v, fmt=fmt), form):
                    left.append(f"{row}/{col} '{v}'")
    say(f"{el.ref}: {n_key} keys set aside and {n_text} cells' keys respelled {printed.form_name(*form)} (seen: {a.seen})")
    if left:
        say(f"  not respelled ({len(left)}: a raised letter or bracket, a key and a mark glued, or a key the text does not end or begin "
            f"with): " + ", ".join(left[:12]) + (" …" if len(left) > 12 else "") + f"; one by one: dig-a key {el.ref}/ROW/COL --set … --seen …")


def written_otherwise(el: Element, row: str, col: str, by: str = "dig-a key") -> list[tuple[str, str]]:
    st = el.state()
    if row not in st["rows"]:
        return []
    fmt, cell = numfmt.of(el.ref.slug, el.ref), (row, col)
    key = el.keys(st).get(cell)
    now = printed.read(st["rows"][row].get(col) or "", key, fmt=fmt, looked=cell in (st.get("key_edits") or {}))
    figures_only = {k for k, v in readers.configured().items() if v.get("compare_figures_only")}
    out = []
    for i in el.open_issues(row, col):
        fb, d = i.get("found_by") or "", i.get("detail") or {}
        other = d.get("before") if fb == "disagreement:overruled" else d.get("token") if fb == "check:pin" else d.get("other") if fb.startswith("disagreement:") else None
        if other is None or "?" in str(other) + now.text or i.get("decision") and not str(i.get("decided_by") or "dig-a").startswith("dig-a"):
            continue
        o = printed.read(str(other), fmt=fmt)
        reader = (el.reading(d["reading"]).get("method") or {}).get("reader") if d.get("reading") else None
        whole = fb.startswith("disagreement:") and fb != "disagreement:overruled" and reader not in figures_only
        parts = printed.doubt(now, o) if whole else [p for p in printed.differ(now, o) if p in printed.FIGURE_PARTS]
        if not parts:
            el.resolve(i["id"], "closes now", by, note=f"with the key {key!r} set apart after a look, '{other}' is this cell's print "
                                                       "written otherwise: no part of it differs")
            out.append((i["id"], str(other)))
    return out


def cmd_note(a):
    ref = Ref.parse(a.ref).need("page", "element") if a.withdraw else Ref.parse(a.ref).need("page", "element", "row")      # a withdrawal names the note, not the cell
    el = Element(ref).must_exist()
    st = el.state()
    if ref.row and ref.row not in st["rows"]:
        raise DigaError(f"{el.ref} has no row {ref.row}")
    if ref.col and ref.col not in [c["id"] for c in st["columns"]]:      # a note on no cell is lost (French ratio unit)
        raise DigaError(f"{el.ref} has no column {ref.col}: its columns are {', '.join(c['id'] for c in st['columns'])}")
    if a.withdraw:
        n = int(a.withdraw.lstrip("n"))
        ev = next((e for e in el.events() if e["n"] == n and e["event"] == "note"), None)
        if not ev:
            raise DigaError(f"{el.ref} has no note n{n}")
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
            raise DigaError(f"'{w}': name a page (p95), pages (p95-102) or a part of a page (p95/exp)")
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
    n = n_rs = 0
    from . import weight as W
    by_weight = getattr(a, "by_weight", False)
    lines: list[tuple[float, int, str]] = []          # with --by-weight: said at the end, the gravest first
    for slug in slugs:
        for el in all_elements(slug, pages=pages):
            if (pages is not None and el.ref.page not in pages) or (part and el.ref.element != part):
                continue
            est = el.state()
            wctx = None
            for i in est["issues"].values():
                if (i["open"] or a.all) and issue_matches(i, est, a):
                    ref = Ref(slug, el.ref.page, el.ref.element, None, i.get("row"), i.get("col"))
                    blank = bool(i.get("row") and i.get("col") and i["open"] and not (est["rows"].get(i["row"], {}).get(i["col"]) or "").strip())
                    codes = " ".join(f"{ax}:{','.join(i[ax])}" for ax in ("why", "evidence") if i.get(ax))
                    if i["open"] and "restored_now" not in est:
                        est["restored_now"] = with_restored(est, el)["restored"]          # once an element, when an open doubt is listed
                    rs = i["open"] and i.get("row") and i.get("col") and (i["row"], i["col"]) in est.get("restored_now", {})
                    kinds = {s.get("kind") == "person" for s in i.get("settles") or []}
                    state_ = (("not told on this copy (R155: a person looked and could not tell it; no figure given)"
                               if any(s.get("kind") == "person" and s.get("untold") for s in i.get("settles") or []) else
                               "stated uncertainty (R138: " + ("no figure given" if any(s.get("kind") == "untold" for s in i.get("settles") or [])
                                                             else "the digit given by arithmetic, read by nobody") + ")"
                               if settles_mod.stated(i.get("settles")) else
                               "restored by checked evidence and a person's reading" if kinds == {True, False} else
                               "restored by a person's reading" if True in kinds else "restored") if rs
                              else "open" if i["open"] else i.get("outcome"))
                    line = (f"{i['id']}  {ref}  {state_}  [{i['found_by']}]{f' [{codes}]' if codes else ''}"
                            f"{' [BLANK CELL: wrong row?]' if blank else ''}"
                            f"{' [low confidence: a candidate, not evidence]' if i['open'] and is_low(i) else ''}  "      # R123.4
                            + (f"'{i['value']}': " if i.get("value") is not None else "") + i["reason"]
                            + (f"   DECIDED MEANWHILE: {i['decision']}" + (f" [use: {i['use']}]" if i.get("use") else "") if i.get("decision") else ""))
                    if by_weight:          # R123.5: how much it matters, said after the line (scripts that read the line read it as before)
                        if wctx is None:
                            wctx = W.context(el, est)
                        w = W.weigh(est, i, wctx, restored=bool(rs)) if i["open"] else {"weight": 0.0, "why": "settled"}
                        lines.append((-w["weight"], len(lines), f"{line}   [weight {w['weight']:.2f}: {w['why']}]"))
                    else:
                        say(line)
                        if part and i["open"] and not rs and i.get("row") and i.get("col") and est.get("kind") == "table":
                            try:                # R132: one table's doubts are listed with what the evidence says of each
                                from . import aligned
                                C_ = aligned.evidence(el, est)
                                ev_ = C_.cell(i["row"], i["col"])
                                for ln in (C_.lines(ev_, i["id"]) if ev_ else []):
                                    say(f"      evidence: {ln}")
                            except Exception:          # noqa: BLE001
                                pass
                    n += 1
                    n_rs += bool(rs)
    for _w, _k, line in sorted(lines):
        say(line)
    say(f"{n} " + ("issues" if a.all else "open issues") + (f" ({n_rs} of them restored: asked of nobody)" if n_rs else ""))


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
            raise DigaError(f"{H.path(slug)} exists; edit it")
        H.path(slug).write_text(H.TEMPLATE.format(slug=slug), encoding="utf-8")
        say(f"wrote {H.path(slug)}: its only unit is `plan`, the survey that fills it in (docs/harness.md)",
            f"next (coordinator): `dig-a harness run {slug} --note FILE` launches the plan agent on Opus (skill new-book). "
            "The coordinator does not do the survey itself.")
        return
    h, st, since = H.state(slug)
    if a.action == "status":
        counts = {}
        for u in st.values():
            counts[u["state"]] = counts.get(u["state"], 0) + 1
        ln = H.learned(slug)
        say(f"{slug}: {len(st)} units: " + ", ".join(f"{n} {k}" for k, n in counts.items()) + f"; {H.learned_text(ln)}; "
            f"a step is due at {H.effective_wave(slug, h)}")
        sl = H.step_line(slug)
        if sl:
            say(sl)
        from . import cost as C
        cl = C.book_line(slug)
        if cl:
            say(cl)
        for uid, u in st.items():
            if u["state"] != "todo" or a.all:
                say(f"  {uid:8} {u['state']:8} {u['unit'].get('title', '')[:50]:50} " + (f"pdf {u['unit']['pages'][0]}-{u['unit']['pages'][-1]}" if u['unit'].get('pages') else "whole book")
                    + (f"  {u.get('by', '')}" if u.get("by") else "") + (f"  (rejected: {u['why'][:60]})" if u.get("why") else ""))
        try:                    # R1/R2/R5/R44: what done units lack today; one source with `dig-a progress` (progress.coverage_now)
            from . import progress as P, track as T
            cv = T.cached(slug, "status", ("coverage_now",), lambda: P.coverage_now(slug))      # kept while what it read is unchanged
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
            from . import refresh as R, track as T
            n = T.cached(slug, "status", ("refresh_summary",), lambda: R.summary(R.book(slug)))
            say(f"refresh: {n['up_to_date']} of {n['units']} accepted units up to date with today's system, {n['stale']} stale ({n['items']} items; "
                f"dig-a harness refresh-list {slug}); {n['refreshed']} refreshed")
            for l_ in H.owed_lines(slug):
                say(l_)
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
            from . import progress as P, track as T
            tl = T.cached(slug, "status", ("trend_line",), lambda: P.trend_line(slug))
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
        try:                    # units accepted with the book's own check pending on places it does not fit (misfits.py)
            from . import misfits as MF
            ml = MF.status_line(slug, st)
            if ml:
                say(ml)
        except Exception as e:     # noqa: BLE001  (a status line never fails the status)
            say(f"check pending: not read ({type(e).__name__}: {e})")
        try:                    # R127: the steps those comments queued, and where each stands
            from . import reachsteps as RS
            for l in RS.status_lines(slug):
                say(l)
        except Exception as e:     # noqa: BLE001  (a status line never fails the status)
            say(f"queued steps: not read ({type(e).__name__}: {e})")
        g = H.gate(slug)
        if g:
            say("GATE: " + g)
        try:                    # R137: dig-a's own step: the books wait only until one is under way; said when they do, and when one is
            pl = H.project_line()
            if pl:
                say(pl)
        except Exception as e:     # noqa: BLE001  (a status line never fails the status)
            say(f"project step: not read ({type(e).__name__}: {e})")
        fb = H.feedback(slug)
        if fb:
            say(f"what agents said about the harness since the last improvement step ({len(fb)}):")
            for l in fb:
                say("  " + l)
        return
    if a.action == "next":
        g = H.project_gate() or H.gate(slug)
        if g:
            raise DigaError(g)
        mine = [u for u in st.values() if u["state"] == "claimed" and u.get("by") == lib.who(a.by)]
        if mine:        # one unit at a time: a second claim leaves the first held by nobody working on it (FAO wave 8)
            raise DigaError(f"you hold {mine[0]['unit']['id']} already: finish it (dig-a harness done) or give it back "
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
            raise DigaError("--report FILE is required")
        run, _ = runner.active_run()
        if not run or run.get("kind") != "comments" or run.get("slug") != slug:
            raise DigaError(f"the comments of {slug} are finished only inside their run (dig-a harness run {slug} --comments)")
        report = Path(a.report).read_text(encoding="utf-8").strip()
        problems = runner.comments_problems(slug, run, h, report)
        if problems:
            log("comments_rejected", unit="comments", comments=run.get("comments"), why="; ".join(problems)[:2000])
            raise DigaError("the comments run is not accepted:\n  " + "\n  ".join(problems))
        log("comments_passed", unit="comments", comments=run.get("comments"), pages=run.get("pages"), report=report)
        say(f"comments {', '.join(run.get('comments') or [])} answered; the pages' checks pass (no unit is marked done)")
        return
    if a.action == "done" and str(a.unit or "").startswith("trial-"):       # a trial: the same checks on its pages, no unit marked done
        from . import runner
        if not a.report or not Path(a.report).is_file():
            raise DigaError("--report FILE is required")
        run, _ = runner.active_run()
        pages = (run or {}).get("pages") if (run or {}).get("unit") == a.unit else None
        if not pages:
            raise DigaError(f"{a.unit}: a trial is finished only inside its run (dig-a harness run {slug} --trial --pages …)")
        report = Path(a.report).read_text(encoding="utf-8").strip()
        problems = H.verify(slug, runner.trial_unit(run), h, fresh=True, report=report)
        if problems:
            log("trial_rejected", unit=a.unit, why="; ".join(problems)[:2000])
            raise DigaError(f"{a.unit} not passed:\n  " + "\n  ".join(problems))
        log("trial_passed", unit=a.unit, report=report, pages=pages)
        say(f"{a.unit} passed (a trial: no unit is marked done)")
        return
    if a.action == "done" and getattr(a, "dry_run", False):
        # what hand-in would refuse now, recorded nowhere (Censo c003: done was the only way to see it, and it accepted the plan at
        # once with a placeholder report). Without --report, the report's own checks are run on an empty one and said apart.
        from . import runner as _R
        if str(a.unit or "").startswith("trial-"):
            run, _ = _R.active_run()
            u_obj = _R.trial_unit(run) if run and run.get("unit") == a.unit else None
            if not u_obj:
                raise DigaError(f"no unit '{a.unit}' in {slug}'s harness")
        else:
            if a.unit not in st:
                raise DigaError(f"no unit '{a.unit}' in {slug}'s harness")
            u_obj = st[a.unit]["unit"]
        if getattr(a, "pages", None):
            sub_pages = _R.parse_pages(a.pages)
            # the unit's own tables are looked for over all its pages: a title page of a table unit holds none
            u_obj = {**u_obj, "pages": [p for p in (u_obj.get("pages") or []) if p in sub_pages] or sub_pages,
                     "table_pages": u_obj.get("pages") or sub_pages}
        report = Path(a.report).read_text(encoding="utf-8").strip() if a.report and Path(a.report).is_file() else ""
        problems = H.verify(slug, u_obj, h, fresh=True, report=report)
        say(f"{a.unit}: " + ("hand-in would accept it now" if not problems else f"hand-in would refuse it ({len(problems)}):\n  " + "\n  ".join(problems))
            + ("" if report else "\n(no --report given: what is said about the report is about an empty one)") + "\nnothing recorded (--dry-run)")
        return 1 if problems else 0
    if a.action == "done":
        if not a.report or not Path(a.report).is_file():
            raise DigaError("--report FILE is required: what was done, errors found, what was not verified, what was improved")
        report = Path(a.report).read_text(encoding="utf-8").strip()
        problems = H.verify(slug, st[a.unit]["unit"], h, fresh=True, report=report)
        _say_ocr_cells(slug, st[a.unit]["unit"])
        _say_legend_marks(slug, st[a.unit]["unit"])
        if problems:
            log("rejected", unit=a.unit, why="; ".join(problems)[:2000])
            raise DigaError(f"{a.unit} not accepted:\n  " + "\n  ".join(problems))
        from . import misfits as MF      # the book's own check set these places aside: accepted, the check pending on the book's step
        pend = MF.pending(slug, st[a.unit]["unit"]) if (h.get("done") or {}).get("checks") else []
        log("done", unit=a.unit, report=report, structure=True, placement=True, faithful=True, refs=True, firstlook=True, legend=True, build=True,
            **({"box_rules": True} if H.box_rules_on(slug, st[a.unit]["unit"], True) else {}),     # R61: accepted under the structure check (a recheck holds it to it)
            **({"check_pending": [c["id"] for c in pend]} if pend else {}))
        say(f"{a.unit} accepted" + (f", its book's check pending on {len(pend)} place{'s' if len(pend) > 1 else ''} it does not fit "
                                    f"({', '.join(c['ref'] for c in pend[:6])}{' …' if len(pend) > 6 else ''}): the book's step answers "
                                    "them on the print; nothing of it waits on a person" if pend else ""))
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
                say(f"pin: {len(pbad)} tables not pinned or stale (placement is asked anyway; a current pin of every table only with `pin = true` under [done] in harness.toml)")
        g = H.gate(slug)
        if g:
            say("GATE: " + g)
        return
    def recheck():
        r = H.recheck(slug, h, st, say, full=getattr(a, "full", False))
        say(f"recheck: {r['run']} units run, {r['skipped']} unchanged since they passed (not run again; --full runs them), "
            f"{r['failing']} no longer pass" + (f", {len(r['held'])} left out (a run is working on them now)" if r.get("held") else "")
            + f"; {r['sec']:.0f} s")
        return r
    if a.action == "recheck" and (a.pages or getattr(a, "after", None)):
        if not a.pages:
            raise DigaError("--after names what changed the pages given with --pages (e.g. --pages 66-69 --after \"a reviewer's answers\")")
        from .limits import parse_pages
        pages = parse_pages(a.pages)
        r = H.after_change(slug, pages, getattr(a, "after", None) or "a change outside a unit run", say=say)
        say(f"{slug} pdf {a.pages}: " + ("no accepted unit on these pages" if r is None else
            f"{r['run']} accepted units checked, {r['skipped']} unchanged since they passed, {r['failing']} fail hand-in now"
            + (f" ({', '.join(r['failed'])}: each owes a refresh, dig-a harness refresh-list {slug} UNIT)" if r["failed"] else "")
            + (f"; {len(r['held'])} left out, a run is working on them" if r.get("held") else "")))
        return
    if a.action == "recheck":
        r = recheck()
        say(f"{r['units']} accepted units rechecked under today's checks; {r['failing']} no longer pass"
            + (f"; {len(r['held'])} left out, a run is working on them now ({', '.join(sorted(r['held'])[:8])}{' …' if len(r['held']) > 8 else ''}): "
               f"dig-a harness recheck {slug} when it has ended" if r.get("held") else ""))
        return
    if a.action == "improve":
        if getattr(a, "dry_run", False):
            raise DigaError("--dry-run is not supported for improve (it always records the step for real): drop --dry-run, or use "
                              "`dig-a harness status` to see what a step would need first")
        if not (a.what and a.result):
            raise DigaError("--what and --result are required: what was tried or changed, and what it measured")
        _require_judged(a, f"dig-a judge library/sources/{slug} --book {slug} --why \"…\"")
        with H.improve_lock(slug):
            return _improve(a, slug, h, st, log, recheck)
    raise DigaError(f"unknown action {a.action}")


def _harness_run(a, slug):
    """R57: dig-a launches the agent (runner.py): `harness run SLUG [UNIT] [--wave|--step|--refresh] [--note FILE] [--dry-run]`, `harness runs SLUG`."""
    from . import runner
    if a.action == "runs" and a.time is not None:
        from . import timesplit
        return timesplit.show(slug, a.time + ([a.unit] if a.unit else []), as_json=a.json, say=say)
    if a.action == "runs":
        rs = runner.list_runs(slug, a.limit or 20)
        for r in rs:
            u = r.get("usage") or {}
            lk = runner.looks_of(r) if r.get("status") == "ended" else None      # R108: pictures the agent opened, crossreads it ran
            say(f"{r['id']:44} {r['kind']:7} {str(r.get('unit') or ''):12} {r['model']:7} {r.get('status'):8} exit {r.get('exit', '-')!s:3} "
                f"{r.get('seconds', '-')!s:>5} s  {runner.money_of(r) if r.get('status') == 'ended' else '$-'}  out {u.get('output', '-')}  "
                + (f"pics {lk['pictures']} xr {lk['crossreads']}  " if lk else "")
                + (f"for {', '.join(r['queued'])} (queued)  " if r.get("queued") else "")        # R127: a step queued by comments
                + f"{str(r.get('why') or '')[:90]}")
        if not rs:
            say(f"no runs of {slug} yet")
        try:                    # R127: steps queued by answered comments that no run has taken yet
            from . import reachsteps as RS
            for it in RS.pending(slug):
                say(f"queued, not started yet: the book's step for comment {it['comment']} ({RS._state_text(it, slug)})")
        except Exception:          # noqa: BLE001
            pass
        return
    if not a.dry_run:
        from . import relay
        relay.need_up(f"dig-a harness run {slug}")
    try:
        if getattr(a, "comments", False):
            return runner.run_comments(slug, note=a.note, dry_run=a.dry_run, say=say)
        if getattr(a, "trial", False):
            if not getattr(a, "pages", None):
                raise DigaError("--trial needs --pages, e.g. --pages 1106-1107 (one to four pdf pages)")
            return runner.run_trial(slug, a.pages, note=a.note, dry_run=a.dry_run, say=say)
        if getattr(a, "until_settled", False) or getattr(a, "triage_only", False):          # R89: units, then triage and runs until nothing is left an agent could settle
            from . import settling
            alone = bool(getattr(a, "triage_only", False))          # R132: the triage alone settles what its evidence settles; nothing else starts
            return settling.run(slug, units=a.units or 0, rounds=a.rounds, note=a.note, dry_run=a.dry_run, say=say,
                                catch_up=not a.no_catch_up and not alone, triage_only=alone)
        if a.wave:
            return runner.run_wave(slug, a.n, note=a.note, dry_run=a.dry_run, say=say)
        return runner.run_one(slug, a.unit, step=a.step, refresh=a.refresh, note=a.note, dry_run=a.dry_run, take_over=a.take_over, say=say)
    except runner.Busy as e:
        print(f"dig-a: {e}", file=sys.stderr)
        return 5


def _say_legend_marks(slug: str, unit: dict) -> None:
    from . import legend as G
    if G.made(slug):
        return
    try:
        lines = G.problems(all_elements(slug, pages=sorted(set(unit.get("pages") or []))))
    except Exception:          # noqa: BLE001
        lines = []
    if lines:
        say(f"marks the book's legend does not cover yet ({slug} has no legend: listed, not refused; its plan or step makes it, "
            f"and from then on hand-in asks each mark; say in the report what you found the book prints for them):")
        for l in lines:
            say("  " + l)


def _say_ocr_cells(slug: str, unit: dict) -> None:
    """Hand-in (`harness done`, also with --refresh): the places on the unit's pages that wait for an agent's first look (R124,
    refresh.ocr_item: figures the OCR reads otherwise, doubts raised because two readings differ, sum gaps nothing explains). None
    reaches a person until an agent has looked; each stays on the unit's refresh list (kind ocr) until it has. A new hand-in is refused
    for them (harness.verify); a refresh of a unit accepted before lists them."""
    from . import refresh as R
    lines = R.ocr_lines(slug, unit)
    if lines:
        say("places an agent looks at first, not looked at yet (none reaches a person before; dig-a first-look REF puts the sums and "
            "the readers on a close crop to each, records what they settle and leaves the rest as doubts with what was tried):")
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
    try:
        sl = R.settle_lines(slug, unit)
    except Exception:          # noqa: BLE001  (a listing never stops a hand-in)
        sl = []
    if sl:          # R132: never a reason to refuse; each stays on `harness refresh-list`, kinds settle and same
        say("cells arithmetic settles, still open or held [settle]: dig-a readings REF --settle-strong --apply closes or restores them, "
            "each with its relation; and restorations resting on `same:` to another column of their own line [same], which dig-a's "
            "check no longer takes: decide each again with the claim that is true (a sum, the figure printed again elsewhere) or "
            "with your look at the cell (R132):")
        for l in sl:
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
        except DigaError:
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
            raise DigaError(f"{a.unit} is not a unit of {slug}")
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
        say(f"  (hand-in is not run here for every unit: its `handin` items are those the last recheck, or the check after a person's "
            f"answer or a run on accepted pages, found; a unit's own list runs it now: dig-a harness refresh-list {slug} UNIT)")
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
        raise DigaError(f"name a unit of {slug}: dig-a harness refresh-list {slug} lists them")
    u = st[a.unit]
    if u["state"] != "done" or u["unit"].get("kind") == "plan":
        raise DigaError(f"{a.unit} is {u['state']}: only an accepted unit is refreshed (a unit not yet done is taken with `harness next`)")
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
            raise DigaError(f"{a.unit} is being refreshed by '{claim.get('by')}' since {str(claim.get('at'))[:16]} "
                             f"(dig-a harness release {slug} {a.unit} --refresh --by THEM gives it back)")
        mine = [x for x in st.values() if x["state"] == "claimed" and x.get("by") == lib.who(a.by)]
        mine += [{"unit": {"id": k}} for k, v in times.items() if v.get("claimed") and v["claimed"].get("by") == lib.who(a.by) and k != a.unit]
        if mine:
            raise DigaError(f"you hold {mine[0]['unit']['id']} already: finish it or give it back before taking another")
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
            raise DigaError(f"{a.unit} has no refresh under way")
        log("refresh_released", unit=a.unit)
        say(f"refresh of {a.unit} given back")
        return
    if a.action == "done":
        if not claim:
            raise DigaError(f"{a.unit} has no refresh under way: start one with dig-a harness refresh {slug} {a.unit} --by NAME")
        if not a.report or not Path(a.report).is_file():
            raise DigaError("--report FILE is required: per item what you did or why it stays, values changed, what you did not verify")
        report = Path(a.report).read_text(encoding="utf-8").strip()
        ch = R.changes_since(slug, u["unit"], claim["at"])
        problems = R.refresh_problems(ch) + H.verify(slug, u["unit"], h, fresh=True)
        problems += [p for p in H.new_work_problems(slug, u["unit"], claim["at"]) if p not in problems]      # R78: what the refresh made is new work
        _say_ocr_cells(slug, u["unit"])          # shown whether the refresh is accepted or not; never a reason to refuse
        if getattr(a, "dry_run", False):          # a dry run records nothing
            say(f"{a.unit}: " + ("the refresh's hand-in would accept it now" if not problems else
                                 f"the refresh's hand-in would refuse it ({len(problems)}):\n  " + "\n  ".join(problems)) + "\nnothing recorded (--dry-run)")
            return 1 if problems else 0
        if problems:
            log("refresh_rejected", unit=a.unit, why="; ".join(problems)[:2000])
            raise DigaError(f"refresh of {a.unit} not accepted:\n  " + "\n  ".join(problems))
        all_les = R.lessons()
        pre_u = R.unit_items(slug, u["unit"])
        after = R.checklist(slug, u["unit"], R.unit_times(slug), all_lessons=all_les, pre=pre_u, handin=False)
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
        rest = R.checklist(slug, u["unit"], R.unit_times(slug), all_lessons=all_les, pre=pre_u, handin=False)      # lessons before now no longer apply; gaps that stay are listed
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
    raise DigaError(f"--refresh goes with refresh, brief, release or done")


def _improve(a, slug, h, st, log, recheck):
    """`harness improve`: the gates, then the step is recorded at once (`improved`), then the benchmark and the recheck, whose results
    follow as `improved_result`: a run cut off by a shell's time limit has still recorded the step (a French step printed 'recorded' and
    never was), and the next `improve` is refused as a duplicate, not run twice."""
    from . import harness as H
    if True:
        from . import misfits as MF, runner as _rn0
        _r0, _ = _rn0.active_run()
        began = _r0.get("started") if _r0 and _r0.get("kind") == "step" and _r0.get("slug") == slug else None
        cg = H.complaint_gate(slug, since=began)
        if cg:
            raise DigaError("the complaints agents reported are not all handled:\n  " + "\n  ".join(cg))
        mf = MF.for_step(slug, st, began)
        if mf:
            raise DigaError(f"{len(mf)} places units said the book's own check does not fit wait on this step: look at each on the print "
                             f"and answer it (dig-a misfit {slug} --taught mNNN --how \"what the check now reads\", or --refused mNNN "
                             "--how \"what the print shows\"):\n  " + "\n  ".join(MF.say(c) for c in mf[:12]))
        bn = H.brief_size_note(slug, h)
        if bn:
            say(bn)
        fb = H.feedback(slug, until=began)
        evs = H.events(slug)
        last = max([i for i, e in enumerate(evs) if e["event"] == "improved"], default=-1)
        cut = H.improved_cut(evs[last]) if last >= 0 else ""
        same_run = last >= 0 and bool(evs[last].get("run")) and evs[last].get("run") == (_r0 or {}).get("id")
        done_units = set() if same_run else {e["unit"] for e in evs if e["event"] in ("done", "refreshed")
                                             and str(e.get("at") or "") >= cut}
        from . import runner as _rn
        _run, _ = _rn.active_run()           # R127: a step queued by comments that reach the whole book rests on those, not on units
        this_step = bool(_run and _run.get("kind") == "step" and _run.get("slug") == slug
                         and not any(e["event"] == "improved" and e.get("run") == _run["id"] for e in evs))
        reach_step = this_step and bool(_run.get("queued"))
        # a step started with a note (the book's purpose widened: plan its new parts) rests on that note, as a queued step rests on
        # its comments; one step per run either way
        noted_step = this_step and bool((_run.get("note") or "").strip())
        rests_on = ("units " + ", ".join(sorted(done_units)) if done_units else "the comments queued for it" if reach_step
                    else f"the note run {_run['id']} was started with" if noted_step else None)
        if last >= 0 and not done_units and not reach_step and not noted_step:     # Indisch recorded two or three steps minutes apart: they inflated the count toward the project step
            raise DigaError(f"a step was recorded at {evs[last]['at'][:16]} and no unit has been done since it began ({cut[:16]}): not recording a second step. "
                             "Finish a unit (`dig-a harness done`) first; to add to the last step, say so in the next unit's report. (A step "
                             "is recorded with no unit between when its run was queued by comments that reach the book, or started with a "
                             "note saying what it is for: `dig-a harness run SLUG --step --note FILE`.)")
        before = next((e.get("fingerprint") for e in evs[last + 1:]                     # the harness as the wave's work began
                       if e["event"] == "claimed" and e["unit"] in done_units), None) or (
            evs[last].get("fingerprint") if last >= 0 and done_units else None)
        now = H.fingerprint(slug, h)
        if fb and now == before and not a.harness_unchanged_because:
            raise DigaError(f"{len(fb)} reports said something about the harness since the last step, and neither harness.toml nor its brief "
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
            raise DigaError(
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
                  expects=getattr(a, "expects", None), rests_on=rests_on,
                  **({"since": began} if began else {}),
                  **cu)
        say(f"improvement step recorded at {rec['at'][:19]}" + (" (harness or brief changed)" if before and now != before else "")
            + "; the benchmark and the recheck follow (their results are added to it; if this run is cut off, run `dig-a harness recheck "
            + slug + "`, never improve again)")
        bench = None
        if (h.get("benchmark") or {}).get("elements"):
            say("re-reading the benchmark tables with the method as it now stands …")
            try:
                bench = run_benchmark(slug, h, lib.who(a.by), skip_unchanged=True)
            except DigaError as e:        # whatever goes wrong with the benchmark must not lose the step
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
        raise DigaError("a step keeps changes only once they are judged useful overall, not ad hoc (R58, R60): run `" + how + "`, then "
                         "pass --judged RUN; or --not-judged-because \"why\" (e.g. nothing was changed)")
    v = runner.last_verdict(rid)
    if not v:
        raise DigaError(f"{rid} is not a judge run with a verdict (dig-a harness runs, or the run folder's verdict.json)")
    if v["verdict"] == "reject":
        raise DigaError(f"the judge rejected the change ({rid}): {v.get('summary', '')[:300]} — what instead: {v.get('what_instead', '')[:300]}")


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
        raise DigaError("say where the store is: dig-a blobs push|pull STORE (an rclone remote such as nc-csic:agents/dig-a-online "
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
        pic_idx = "" if r.get("whole") else f" ▣{r['k'] + 1}"
        say(f"{r['id']:12} {r['ref'].split('/', 1)[1]}/{r['row']}/{r['col']}{pic_idx}  box {r['box']}"
            + (f"  shows: {r['shows']}" if r.get("shows") else "") + (f"  = {r['corresponds']}" if r.get("corresponds") else ""))
    say(f"{len(recs)} pictures")


def cmd_over(a):
    """`dig-a over SCRIPT`: the script's each(el, st) over every element of the library, on all processors (src/diga/over.py)."""
    from . import over
    if not Path(a.script).is_file():
        raise DigaError(f"{a.script} is not a file: a Python script defining each(el, st), returning what it has to say of the element or None")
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
    after enough book steps a project step is due, and no book hands out work until one is under way (R137: on its own copy of
    dig-a's code; its change reaches the repository only if a judge keeps it)."""
    from . import harness as H
    if a.action == "run":          # R57: the project step (or a tool change, --task FILE) is a run dig-a launches, on Opus
        from . import runner
        return runner.run_project(task=a.task, note=a.note, dry_run=a.dry_run, say=say)
    if a.action == "land":         # R137: a change its judge kept that could not be brought in when its run ended
        from . import runner
        return runner.land_project(a.run_id, say=say)
    if a.action == "recheck":      # R137: the books' recheck after a project step, by itself (a recorded step starts it in the background)
        os.environ["DIGA_BY"] = a.by or os.environ.get("DIGA_BY") or "dig-a project recheck"      # (the lock says who holds it)
        with H.project_lock():
            _project_recheck(H)
        return
    steps, lines = H.project_since()
    if a.action == "status":
        from . import runner
        s = H.project_step()
        say(f"{steps} book improvement steps since the last project step (one is due every {H.PROJECT_EVERY}); {len(lines)} harness lines")
        if s["state"] == "running":
            say(f"a project step is under way: run {s['run']} since {str(s['at'])[:16]}, on its own copy of dig-a's code"
                + (" (one was due)" if s["due"] else "") + ". No book waits for it. When its agent ends, its change is judged; kept, it is "
                "brought into this checkout and recorded, and the coordinator commits it (the run's last lines say how).")
        else:
            say(H.project_gate(s) or "no project step due")
            if s["state"] == "failed":          # what the run left and what the coordinator does, as its own last lines said
                if not s["due"]:
                    say(f"the last one started (run {s['run']}, {str(s['at'])[:16]}) ended with nothing brought in: {' '.join(str(s['why']).split())[:600]}")
                r = runner.find_run(s["run"] or "")
                if runner.on_copy(r) and r.get("status") == "ended":
                    say(*runner.project_next(r))
        # the last steps; older logs hold other events too (project_recheck, coordinator_item) with no 'what'
        for e in [e for e in H.project_events() if e.get("event") == "project_improved"][-3:]:
            say(f"  {e.get('at', '')[:16]}  {(e.get('what') or e.get('text') or '?')[:150]}"
                + (f"  [run {e['run']}" + (f", kept by judge {e['judge']}" if e.get("judge") else "") + "]" if e.get("run") else ""))
        try:                    # R137: where the books' recheck after the last step stands, and whether its change is committed
            rs = H.project_recheck_state()
            if rs:
                say(rs)
            last = next((e for e in reversed(H.project_events()) if e.get("event") == "project_improved"), None)
            r = runner.find_run(last.get("run") or "") if last and last.get("judge") else None
            files = runner.change_files(Path(r["dir"]) / "change.diff") if r and r.get("landed") else []
            git = lambda *args: subprocess.run(["git", *args], cwd=runner.REPO, capture_output=True, text=True).stdout.strip()   # noqa: E731
            # not committed yet: no commit names the run, and files of its change (its own, not whatever else is uncommitted
            # there) still show as changed
            if files and not git("log", "-1", "--format=%H", "-F", "--grep", r["id"]) and git("status", "--porcelain", "--", *files):
                say(runner.project_next(r)[0])
        except Exception:          # noqa: BLE001  (a status line never fails the status)
            pass
        try:                    # R127: project steps queued by comments whose cause is dig-a
            from . import reachsteps as RS
            for l in RS.project_lines():
                say(l)
        except Exception:          # noqa: BLE001
            pass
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
                    say(f"[{slug} {c['id']} x{len(c['units'])} fix ready, awaiting refresh] {H.refresh_fix_line(slug, c['id'], next((k for k, v in H.comment_complaints(slug).items() if c['id'] in v), None), [slug])}")
                elif c["status"] == "open" and c["scope"] == "dig-a":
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
            raise DigaError("--what and --result are required")
        from . import runner
        run = runner.active_run()[0]
        copy = runner.on_copy(run)          # R137: a project step on its copy of dig-a's code hands the step in; its judge follows,
        if not copy:                        # on exactly what it changed (runner.project_ends), so none is asked for here
            _require_judged(a, "dig-a judge src docs --why \"…\"")
        last = next((e for e in reversed(H.project_events()) if e["event"] == "project_improved"), None)
        now = H.project_fingerprint()
        # a duplicate is the same step recorded again: no book step, no harness line AND dig-a unchanged since it.
        # Changes made by fix agents between steps (no book step in between) are new work and are recorded.
        if last and not lines and H.project_since()[0] == 0 and last.get("fingerprint") == now:
            raise DigaError(f"a project step was recorded at {last['at'][:16]} and nothing has come in since (no book step, "
                             "dig-a unchanged): not recording it twice")
        if lines and last and last.get("fingerprint") == now and not a.unchanged_because:
            raise DigaError(f"{len(lines)} harness lines since the last project step and dig-a (src/, docs/, tests/) has not changed: "
                             "change it, or say why not with --unchanged-because")
        from . import progress as P
        if not a.expects:
            raise DigaError("--expects is required: which progress numbers this step should move and which way, e.g. "
                             f"--expects \"first_error_vlm:down, min_per_unit:down\" (names: {', '.join(P.METRICS)}); "
                             "the next step's `project feedback` shows whether they moved")
        a.expects_parsed = [[m, d] for m, d in P.parse_expects(a.expects)]
        from . import refresh as R      # part C: how accepted units catch up with this step, refused like the tests
        prev_ck = next((e.get("checklist") for e in reversed(H.project_events()) if e.get("event") == "project_improved" and e.get("checklist")), None)
        a.catch_up = R.catch_up(a.refresh_item, a.no_refresh_because, project=True, last_checklist=prev_ck)
        if copy:
            return _project_hand_in(a, run, now)
        with H.project_lock():
            _project_improve(a, H, lines, now)
        return


def _project_step_said(a) -> dict:
    """A project step in its agent's words, as `project improve` was given it: what the record keeps (harness.project_record)."""
    return {"what": a.what, "result": a.result, "by": lib.who(a.by), "unchanged_because": a.unchanged_because,
            "expects": getattr(a, "expects_parsed", None), **(getattr(a, "catch_up", None) or {})}


def _project_hand_in(a, run, now):
    """`project improve` in a project step's own copy of dig-a's code (R137): the whole suite on what it changed, there (refused
    while a test fails for the change, so that the agent, still at work, mends it); then the step is handed in: its words and
    the change they stand for are kept in the run folder (step.json), and nothing is recorded or rechecked yet. What follows
    the agent's end decides: a judge on exactly this change; kept, it is brought into the repository and recorded
    (runner.project_ends)."""
    from . import runner, settling
    root, folder = Path(run["root"]), Path(run["dir"])
    change = settling.copy_change(root, run["base"])
    tail = None
    if change.strip():
        say("running the whole suite on your change, in your copy …")
        ok, tail = settling.tests_in(root, keep=folder / "tests.out", change=change)
        if not ok:
            raise DigaError("the tests do not pass on your change; a project step leaves them passing: " + tail)
    elif not a.unchanged_because:
        raise DigaError("nothing is changed in dig-a in your copy (src/, docs/, tests/, AGENTS.md): change it, or say why not with "
                         "--unchanged-because \"…\"")
    step = {**_project_step_said(a), "at": lib.now(), "fingerprint": now, "change": runner.change_id(change) if change.strip() else None,
            "tests": tail}
    tmp = folder / f".step.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(step, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(folder / runner.HANDED_IN)
    say((f"handed in (run {run['id']}): the suite on your change: {tail}." if tail else
         f"handed in (run {run['id']}): nothing changed in dig-a, as you say."),
        "It is not in the repository, and nothing is recorded yet. When you end, dig-a has exactly this change judged and, only if "
        "it is kept, brings it into the repository, records the step, writes the complaint closures you named and rechecks every "
        "book. If you change the code again, run this command again. Otherwise end now, with your final answer.")


def _project_improve(a, H, lines, now):
    """A project step recorded by hand, on the repository as it stands (the maintainer's escape; a project run hands in from its
    copy instead, _project_hand_in): tests, then the step is recorded (`project_improved`), then every book is rechecked
    (_project_recheck). Cut off after the record, the step stands."""
    root = Path(__file__).resolve().parents[2]
    say("running the tests …")
    t = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", str(root / "tests")], capture_output=True, text=True)
    if t.returncode:
        raise DigaError("the tests fail; a project step leaves them passing:\n" + t.stdout[-1500:])
    rec = H.project_record(_project_step_said(a), lines, now, **({"run": os.environ["DIGA_RUN"]} if os.environ.get("DIGA_RUN") else {}))
    say(f"tests pass; project step recorded at {rec['at'][:19]}. Rechecking every book (in parallel; units unchanged since they "
        "passed are not run again) …")
    _project_recheck(H)


def _project_recheck(H):
    """Every book rechecked at once under dig-a as it stands (each book's units in its own process, units unchanged since they
    passed skipped), and the result added to the last step recorded (`project_recheck`). It holds no unit, no book and no gate
    (R137): runs start and go on beside it, and an accepted unit a run is working on is left out (harness.recheck). It writes
    each book's cache (the passes remembered, the checks' kept results) and this one line of the project's log; nothing in a
    book's own folder."""
    import threading
    import time as _t
    root = Path(__file__).resolve().parents[2]
    last = next((e for e in reversed(H.project_events()) if e.get("event") == "project_improved"), None)
    rec = {"at": last["at"] if last else None}
    rechecked, left_out, t0, mu, slots = {}, {}, _t.time(), threading.Lock(), threading.Semaphore(4)

    def one(slug):
        with slots:
            _one(slug)

    def _one(slug):
        proc = subprocess.Popen([sys.executable, "-m", "diga", "harness", "recheck", slug], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, cwd=root)
        out, held = [], {}
        for line in proc.stdout:
            out.append(line.rstrip())
            m = re.match(r"\s*unit (.+?) is being worked now by (.+?): left out", line)          # (harness.recheck's own line)
            if m:
                held[m.group(1)] = m.group(2)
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
            if held:          # every unit left out because a run was working on it, by name, with that run: `project status` names them
                left_out[slug] = held
            say(f"{slug}: {res}  ({_t.time() - t0:.0f} s)")
    ths = [threading.Thread(target=one, args=(slug,)) for slug in H.books()]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    lib.append_jsonl(H.project_log(), lambda ex: {"event": "project_recheck", "at": lib.now(), "step_at": rec["at"], "recheck": rechecked,
                                                  "sec": round(_t.time() - t0), **({"left_out": left_out} if left_out else {})})
    say(f"every book rechecked in {_t.time() - t0:.0f} s" + (f" (after the project step recorded at {rec['at'][:19]})" if rec["at"] else ""))
    for line in H.left_out_lines(left_out):
        say(line)


def cmd_complaints(a):
    """The complaints agents make in their `harness:` lines, filed and counted until fixed or rejected."""
    from . import harness as H
    slug = lib.source(a.source)["slug"]
    cs = H.complaints(slug)
    rid = os.environ.get("DIGA_RUN")      # R63: which run closed a complaint, so a comment's chain can name the step that took it
    from . import runner as _rn
    _run = _rn.active_run()[0] if rid else None
    # R137: a project step works on a copy of dig-a's code, and what it says of a book's complaints (fixed, awaiting refresh,
    # rejected) is true only once its change is in dig-a: taken down in its run folder, written to the book when it is kept
    later = _rn.on_copy(_run) and _rn.changes_book(a)

    def log(**e):                         # only writing needs a name
        ev = {"at": lib.now(), "by": lib.who(a.by), **e, **({"run": rid} if rid else {})}
        if later:
            _rn.say_later(_run, slug, ev)
            say(f"(taken down for run {rid}, not written to {slug} yet: it is, when this run's change is kept and brought into dig-a; "
                "until then the complaint stands as it was)")
            return ev
        return lib.append_jsonl(H.complaints_path(slug), lambda ex: ev)
    if a.unfiled:          # per report, its whole harness section (c035): a unit's second report is listed too
        for r in H.unfiled_reports(slug):
            say(f"{r['unit']} (report of {r['at'][:16]}): {r['text']}")
        return
    if a.file:
        # c035: the filing names the reports of the unit it files (those unfiled now), unless it is the unit's own run filing its
        # own complaint, which files only that run's report (fao-crops-1953 c059)
        if not H.own_run(rid, a.file):
            stamp = [r["at"] for r in H.unfiled_reports(slug) if r["unit"] == a.file]
            _log0 = log

            def log(**e):          # noqa: F811
                return _log0(**e, reports=stamp)
        if a.same:
            if a.same not in cs:
                raise DigaError(f"no complaint {a.same}")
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
                    raise DigaError(f"--recurs {r}: no complaint {rid} in {bk or slug}")
            found = [] if rec else [f"{x['slug']}:{x['id']}" for x in H.recurs_of(a.text)[:4]]
            rec = [r if ":" in r else f"{slug}:{r}" for r in rec] + found
            log(event="new", id=cid, unit=a.file, text=a.text, scope={"diga": "dig-a"}.get(a.scope_new, a.scope_new) or "book",
                **({"recurs": rec} if rec else {}))
            say(f"{cid} filed from {a.file}: {a.text[:100]}")
            if rec:
                say(f"  RECURS: the same cause was marked fixed before ({', '.join(rec)}{', found by its words' if found else ''}): "
                    "say in the fix why the earlier one did not hold")
        else:
            why = (getattr(a, "nothing", None) or "").strip()
            if len(why) < 10:      # a --text left out (a quoting slip) was recorded as 'nothing to file' without a word (TDC step)
                raise DigaError(f"--file {a.file} files: --text \"…\" (a new complaint), --same cNNN (seen again), or --nothing \"why its "
                                 f"harness line needs no complaint\" (at least a few words)")
            log(event="nothing", id="-", unit=a.file, why=why)
            say(f"{a.file}: its harness lines need no complaint: {why}")
        return
    if getattr(a, "claim", None):     # R57: a claim about dig-a, checked against its code and docs
        cid = a.claim
        if cid not in cs:
            raise DigaError(f"no complaint {cid}")
        if bool(a.verified) == bool(a.refuted):
            raise DigaError("say what checking it found: --verified \"how (code, docs, a command tried)\" or --refuted \"why\" [--in-part]")
        if a.in_part and not a.refuted:
            raise DigaError("--in-part goes with --refuted: the part that holds stays open")
        claim = "verified" if a.verified else ("refuted in part" if a.in_part else "refuted")
        log(event="claim", id=cid, claim=claim, how=a.verified or a.refuted)
        say(f"{cid}: the claim about dig-a is {claim}: {a.verified or a.refuted}")
        return
    for key, ev in (("fixed", "fixed"), ("rejected", "rejected"), ("reopen", "reopened"), ("awaiting_refresh", "awaiting_refresh")):
        cid = getattr(a, key)
        if cid:
            if cid not in cs:
                raise DigaError(f"no complaint {cid}")
            if ev != "reopened" and not a.how:
                raise DigaError("--how is required: what was changed, or why it is not a problem")
            log(event=ev, id=cid, how=a.how)
            say(f"{cid} {ev.replace('_', ' ')}" + (f": {a.how}" if a.how else ""))
            if ev == "awaiting_refresh":
                say("  " + H.refresh_fix_line(slug, cid, next((k for k, v in H.comment_complaints(slug).items() if cid in v), None), [slug]))
            return
    if a.scope:
        cid, scope = a.scope[0], {"diga": "dig-a"}.get(a.scope[1], a.scope[1])
        log(event="scope", id=cid, scope=scope)
        say(f"{cid} is a {scope} complaint" + (" (the project step must handle it)" if scope == "dig-a" else ""))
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
    hsh.update(os.environ.get("DIGA_VLM_MODEL", "").encode())
    default_r = readers.default_reader("table")
    if default_r != "vlm":
        hsh.update(default_r.encode())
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
            self.old = os.environ.get("DIGA_VLM_MODEL")
            os.environ["DIGA_VLM_MODEL"] = self.model

    def __exit__(self, *exc):
        if self.model:
            if self.old is None:
                os.environ.pop("DIGA_VLM_MODEL", None)
            else:
                os.environ["DIGA_VLM_MODEL"] = self.old


def _bench_read(slug, el, st, box, hint, ccols, model=None, reader: str | None = None) -> dict:
    """One benchmark read of a table: {"wrong", "present"} or {"wrong": None, "error"}; ServiceBusy/ServiceFailing go up."""
    use_reader = reader or readers.default_reader(st["kind"])
    try:
        cols, rows, _m, _ = readers.read(use_reader, slug, el.ref.page, st["kind"], box, hint)
    except (readers.ServiceBusy, readers.ServiceFailing):
        raise
    except DigaError as e:
        return {"wrong": None, "error": str(e)[:200]}
    return {"wrong": _figures_wrong(st, {"columns": cols, "rows": rows}, ccols), "present": _present_share(st, ccols, cols, rows)}


def bench_table(slug, el, st, box, hint, runs: int, model=None, say_=None, reader: str | None = None) -> dict:
    """Read one benchmark table `runs` times and score it robustly (R43): a degenerate read (none, empty, rows shifted, or far more wrong
    than the other read: progress.bad_run) is retried once and left out; the score is the better of two good reads, or the median of
    three or more. Returns {"runs": [wrong…], "flags": [why or None…], "score", "total"} (all reads kept, the bad ones flagged)."""
    from concurrent.futures import ThreadPoolExecutor
    from . import progress as P
    ccols = [c["id"] for c in st["columns"]][1:]
    total = sum(1 for r in st["rows"].values() for c in ccols if re.search(r"\d", r.get(c) or ""))
    with _model_env(model):
        if runs > 1:
            if say_:
                say_(f"{runs} parallel reads")
            with ThreadPoolExecutor(max_workers=min(runs, 6)) as pool:
                reads = list(pool.map(lambda _: _bench_read(slug, el, st, box, hint, ccols, reader=reader), range(runs)))
        else:
            if say_:
                say_("read 1/1")
            reads = [_bench_read(slug, el, st, box, hint, ccols, reader=reader)]

        def flags():
            ws = [r["wrong"] for r in reads]
            return [P.bad_run(r["wrong"], ws[:i] + ws[i + 1:], total, r.get("present")) for i, r in enumerate(reads)]
        fl = flags()
        if any(fl):                    # one retry for a degenerate read (French p110/imp: 195 against 2)
            if say_:
                say_(f"a degenerate read ({next(f for f in fl if f)}): reading once more")
            reads.append(_bench_read(slug, el, st, box, hint, ccols, reader=reader))
            fl = flags()
    good = [r["wrong"] for r, f in zip(reads, fl) if not f and r["wrong"] is not None]
    every = [r["wrong"] for r in reads if r["wrong"] is not None]
    score = P.robust(good) if good else P.robust(every)
    return {"runs": [r["wrong"] for r in reads], "flags": fl, "score": score, "total": total, "all_degenerate": not good and bool(every)}


BENCH_SCORING = "robust-v1"      # per table: degenerate reads retried once and left out; better of two, median of three (project step 15)


def _bench_baseline_sig(slug: str, ref_s: str, st: dict, box, hint: str | None, reader: str | None = None) -> str:
    import hashlib
    rdr = reader or readers.default_reader(st.get("kind") or "table")
    if readers.is_custom(rdr):
        prov_name, prov_model, prov_url = "custom", rdr, ""
    else:
        chosen = readers.parse_reader(rdr) if rdr != "vlm" else None
        if rdr == "vlm" or chosen:
            prov_name, prov_cfg = readers.provider_cfg(chosen[0] if chosen else None)
            prov_model = (chosen[1] if chosen and chosen[1] else None) or prov_cfg.get("model")
            prov_url = prov_cfg.get("base_url") or ""
        else:
            prov_name, prov_model, prov_url = "reader", rdr, ""
    src = lib.source_dir(slug)
    notes_p = src / "notes.md"
    notes_txt = notes_p.read_text(encoding="utf-8", errors="replace")[:6000] if notes_p.is_file() else ""
    rdr_sig = hashlib.sha1(Path(readers.__file__).read_bytes()).hexdigest()[:12]
    key_conv = printed.convention(slug) if hasattr(printed, "convention") else ""
    payload = json.dumps([
        slug, ref_s, st.get("version"), box, hint or "", notes_txt, repr(numfmt.of(slug)), str(key_conv),
        prov_name, prov_model, prov_url, bool(readers.MARKUP), rdr_sig, BENCH_SCORING,
    ], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def _cached_baseline(slug: str, ref_s: str, bsig: str, runs: int, max_age_hours: float = 24.0) -> dict | None:
    """Reuse a recent matching baseline score from benchmark.jsonl when table, hint, box, notes, and model are unchanged."""
    from datetime import datetime, timezone
    recs = lib.read_jsonl(lib.source_dir(slug) / "benchmark.jsonl")
    now = datetime.now(timezone.utc)
    for rec in reversed(recs):
        if rec.get("scoring") != BENCH_SCORING:
            continue
        at_s = rec.get("at")
        if at_s and max_age_hours > 0:
            try:
                dt = datetime.fromisoformat(str(at_s).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if (now - dt).total_seconds() > max_age_hours * 3600:
                    continue
            except ValueError:
                pass
        sigs = rec.get("baseline_sigs") or {}
        if sigs.get(ref_s) != bsig:
            continue
        if rec.get("trial"):
            if rec.get("repeat") != runs:
                continue
            p = (rec.get("per") or {}).get(ref_s)
            if isinstance(p, dict) and p.get("baseline_score") is not None and len(p.get("baseline") or []) >= runs:
                return {"runs": list(p["baseline"]), "flags": list(p.get("baseline_flags") or []),
                        "score": p["baseline_score"], "total": p["total"], "cached": True}
        else:
            p = (rec.get("per") or {}).get(ref_s)
            rlist = (rec.get("runs") or {}).get(ref_s)
            flist = list((rec.get("flags") or {}).get(ref_s) or [])
            base_runs = len(rlist) - (1 if any(flist) and len(rlist) > runs else 0) if isinstance(rlist, list) else 0
            if isinstance(p, list) and len(p) == 2 and isinstance(p[0], int) and base_runs == runs:
                return {"runs": list(rlist), "flags": flist,
                        "score": p[0], "total": p[1], "cached": True}
    return None


def _run_benchmark(slug, cfg, by, quiet, repeat, sig=None):
    from concurrent.futures import ThreadPoolExecutor
    per, tw, tt, spread, flags, means = {}, 0, 0, {}, {}, 0
    busy = False
    jobs = []
    for spec in cfg.get("elements", []):
        ref_s, _, hint_file = spec.partition("|")
        el = Element(Ref.parse(f"{slug}/{ref_s}"))
        if not el.exists():
            continue
        st = el.state()
        first = next((el.reading(e["reading"]) for e in el.events() if e["event"] == "reading"), None)
        box = (first or {}).get("box") or el.reading(st["base"]).get("box")
        hint = (lib.source_dir(slug) / hint_file).read_text(encoding="utf-8").strip() if hint_file else None
        runs = repeat or cfg.get("repeat", 2)
        jobs.append((ref_s, el, st, box, hint, runs, _bench_baseline_sig(slug, ref_s, st, box, hint)))
    baseline_sigs = {ref_s: bsig for ref_s, *_rest, bsig in jobs}

    def _one(job):
        ref_s, el, st, box, hint, runs, _bsig = job
        return ref_s, bench_table(slug, el, st, box, hint, runs)

    ordered: list[tuple[str, dict]] = []
    try:
        if len(jobs) > 1:
            if not quiet:
                say(f"  benchmark: reading {len(jobs)} tables in parallel …")
            with ThreadPoolExecutor(max_workers=min(len(jobs), 6)) as pool:
                ordered = list(pool.map(_one, jobs))
        else:
            for job in jobs:
                ordered.append(_one(job))
    except readers.ServiceBusy:
        busy = "service busy"
    except readers.ServiceFailing:
        busy = "service failing"

    for ref_s, r in ordered:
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
           "per": per, "failed": failed, "runs": spread, "flags": flags, "sig": sig, "baseline_sigs": baseline_sigs}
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
    "another reader (--reader diga-suite:4bit / diga-vlm:4bit / vlm)",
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
        raise DigaError("--box: 'page' (the whole page) or 'pad:N' (permille added round each table's box; negative shrinks)")
    if not box:             # Mappas c037: a valid pad:15 was answered with the message about the spec
        raise DigaError(f"--box {spec}: a benchmark table has no box of its own to pad (read from the whole page); use --box page, "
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
        raise DigaError(f"{slug} has no [benchmark] elements in harness.toml: list 3-4 settled tables of different layouts first")
    if not a.change:
        raise DigaError("--change \"…\" is required: what is tried, in a few words (dig-a reading-trial BOOK --ideas lists some)")
    trial_reader_opt = getattr(a, "reader", None)
    if not (a.hint or a.prompt_note or a.box or trial_reader_opt or a.model or a.markup):
        raise DigaError("say what changes: --hint FILE, --prompt-note TEXT, --box pad:N|page, --reader READER, --model NAME or --markup")
    new_hint = None
    if a.hint:
        hp = Path(a.hint) if Path(a.hint).is_file() else lib.source_dir(slug) / a.hint
        if not hp.is_file():
            raise DigaError(f"--hint {a.hint}: no such file (a path, or a file in the book's folder)")
        new_hint = hp.read_text(encoding="utf-8").strip()
    specs = [x for x in cfg["elements"] if not a.tables or x.partition("|")[0] in a.tables]
    if not specs:
        raise DigaError(f"--tables names none of the benchmark tables: {', '.join(x.partition('|')[0] for x in cfg['elements'])}")
    runs = a.repeat or cfg.get("repeat", 2)
    import time
    from concurrent.futures import ThreadPoolExecutor
    limit = float(cfg.get("max_minutes", 20)) * 60 * 2
    readers.DEADLINE = time.monotonic() + limit if limit > 0 else None
    prepared_specs = []
    for spec in specs:
        ref_s, _, hint_file = spec.partition("|")
        el = Element(Ref.parse(f"{slug}/{ref_s}"))
        if not el.exists():
            continue
        st = el.state()
        first = next((el.reading(e["reading"]) for e in el.events() if e["event"] == "reading"), None)
        box = (first or {}).get("box") or el.reading(st["base"]).get("box")
        t_box = _trial_box(box, a.box)
        hint = (lib.source_dir(slug) / hint_file).read_text(encoding="utf-8").strip() if hint_file else None
        t_hint = new_hint if new_hint is not None else hint
        if a.prompt_note:
            t_hint = ((t_hint or "") + "\n" + a.prompt_note).strip()
        bsig = _bench_baseline_sig(slug, ref_s, st, box, hint)
        prepared_specs.append((ref_s, el, st, box, t_box, hint, t_hint, bsig))

    fresh_base = bool(getattr(a, "fresh_baseline", False))
    base_res: dict[str, dict] = {}
    trial_res: dict[str, dict] = {}
    baseline_sigs = {ref_s: bsig for ref_s, *_r, bsig in prepared_specs}
    need_base = []
    for item in prepared_specs:
        ref_s, _el, _st, _box, _t_box, _hint, _t_hint, bsig = item
        hit = None if fresh_base else _cached_baseline(slug, ref_s, bsig, runs)
        if hit is not None:
            base_res[ref_s] = hit
        else:
            need_base.append(item)

    per, base_t, trial_t, figs = {}, 0, 0, 0
    try:
        global_mut = bool(a.model or a.markup)
        if not global_mut:
            # No global env/MARKUP mutation: run all needed baselines + all trials concurrently!
            tasks = [("base", it) for it in need_base] + [("trial", it) for it in prepared_specs]
            if tasks:
                say(f"  reading-trial: {len(need_base)} baseline + {len(prepared_specs)} trial tables in parallel ({len(base_res)} baseline cached) …")
                with ThreadPoolExecutor(max_workers=min(8, max(2, len(tasks)))) as pool:
                    futs = []
                    for arm, it in tasks:
                        ref_s, el, st, box, t_box, hint, t_hint, _bsig = it
                        use_box, use_hint = (box, hint) if arm == "base" else (t_box, t_hint)
                        use_reader = None if arm == "base" else (trial_reader_opt or readers.default_reader(st["kind"]))
                        futs.append((arm, ref_s, pool.submit(bench_table, slug, el, st, use_box, use_hint, runs, reader=use_reader)))
                    for arm, ref_s, f in futs:
                        (base_res if arm == "base" else trial_res)[ref_s] = f.result()
        else:
            if need_base:
                say(f"  reading-trial: {len(need_base)} baseline tables in parallel ({len(base_res)} cached) …")
                with ThreadPoolExecutor(max_workers=min(8, max(1, len(need_base)))) as pool:
                    futs = [(it[0], pool.submit(bench_table, slug, it[1], it[2], it[3], it[5], runs)) for it in need_base]
                    for ref_s, f in futs:
                        base_res[ref_s] = f.result()
            if prepared_specs:
                say(f"  reading-trial: {len(prepared_specs)} trial tables in parallel …")
                with _model_env(a.model), readers.markup_on(bool(a.markup)):
                    with ThreadPoolExecutor(max_workers=min(8, max(1, len(prepared_specs)))) as pool:
                        futs = []
                        for it in prepared_specs:
                            t_rdr = trial_reader_opt or ("vlm" if a.model and readers.is_custom(readers.default_reader(it[2]["kind"])) else readers.default_reader(it[2]["kind"]))
                            futs.append((it[0], pool.submit(bench_table, slug, it[1], it[2], it[4], it[6], runs, reader=t_rdr)))
                        for ref_s, f in futs:
                            trial_res[ref_s] = f.result()
        for ref_s, *_ in prepared_specs:
            b, t = base_res[ref_s], trial_res[ref_s]
            per[ref_s] = {"baseline": b["runs"], "baseline_flags": b["flags"], "trial": t["runs"], "trial_flags": t["flags"],
                          "baseline_score": b["score"], "trial_score": t["score"], "total": b["total"]}
            if b["score"] is None or t["score"] is None:
                say(f"  {ref_s}: no score ({'baseline' if b['score'] is None else 'trial'} could not be read): left out")
                continue
            base_t, trial_t, figs = base_t + b["score"], trial_t + t["score"], figs + b["total"]
            ctag = " [cached]" if b.get("cached") else ""
            say(f"  {ref_s:28} baseline {b['score']}{ctag} (runs {b['runs']}), trial {t['score']} (runs {t['runs']}) of {b['total']}")
    except (readers.ServiceBusy, readers.ServiceFailing) as e:
        raise DigaError(f"reading trial not finished: {e}; nothing recorded, run it again when the service answers")
    finally:
        readers.DEADLINE = None
    if not figs:
        raise DigaError("no table could be scored in both arms: nothing recorded")
    nz = P.benchmark_noise(slug)
    noise = max(2, round(nz["noise"] * figs / nz["figures"])) if nz else max(2, round(0.01 * figs))
    d = base_t - trial_t
    verdict = "better" if d > noise else "worse" if -d > noise else "no measured difference"
    kept = verdict == "better"
    opts = {k: v for k, v in (("hint", a.hint), ("prompt_note", a.prompt_note), ("box", a.box), ("reader", trial_reader_opt), ("model", a.model), ("markup", a.markup)) if v}
    rec = lib.append_jsonl(lib.source_dir(slug) / "benchmark.jsonl", lambda ex: {
        "at": lib.now(), "by": lib.who(a.by), "trial": True, "change": a.change, "options": opts, "repeat": runs, "scoring": BENCH_SCORING,
        "figures": figs, "baseline": base_t, "trial_wrong": trial_t, "wrong": trial_t, "noise": noise, "noise_from": "history" if nz else "1% default",
        "verdict": verdict, "kept": kept, "per": per, "baseline_sigs": baseline_sigs})
    exp_path = lib.source_dir(slug) / "method" / "experiments.toml"
    base_key = "reading_trial_" + rec["at"][:19].replace("-", "").replace(":", "").replace("T", "_")
    key = base_key
    existing = exp_path.read_text(encoding="utf-8") if exp_path.exists() else ""
    seq = 2
    while f"[{key}]" in existing:
        key = f"{base_key}_{seq}"
        seq += 1
    toml = (f"[{key}]\nwhat = {json.dumps('reading trial: ' + a.change)}\n"
            f"trial = {json.dumps(f'{len(per)} benchmark tables, {runs} reads per arm, scored robustly (better of two, degenerate reads retried); options {opts}')}\n"
            f"result = {json.dumps(f'{verdict}: {trial_t} figures wrong against {base_t} for the current method, of {figs}; noise ±{noise}' + ('; keep it: make it the method (hint file, box, brief)' if kept else '; not kept'))}\n"
            f"kept = {'true' if kept else 'false'}\nby = {json.dumps(lib.who(a.by))}\n")
    _append_toml(exp_path, toml)
    say(f"{slug}: with the change {trial_t} of {figs} figures wrong, the current method {base_t} (noise ±{noise}): {verdict}"
        + ("; KEEP it: make it the book's method (hint file in [benchmark] and the brief)" if kept else "; not kept"))
    say(f"recorded as a trial in benchmark.jsonl and method/experiments.toml [{key}] (not the book's score)")


def cmd_benchmark(a):
    """Re-read the book's benchmark tables with its current method; print the score and the history."""
    from . import harness as H
    slug = lib.source(a.source)["slug"]
    h = H.load(slug)
    if not (h.get("benchmark") or {}).get("elements"):
        raise DigaError(f"{slug} has no [benchmark] elements in harness.toml: list 3-4 settled tables of different layouts")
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


# R121: a lesson written before a rule changed is served with the rule that replaced it, not as advice (the audit: lessons still said
# 'type the table from the bands' after R111)
SUPERSEDED = [(re.compile(r"\b(typ(e|ed|ing)\b.{0,40}\b(tables?|figures|rows|scan|crops?|bands?|by eye)\b|"
                          r"\b(tables?|figures|lines)\b.{0,20}\btyped\b|(own )?transcri(be|bed|ption)\b|retyp)", re.I),
               "figures come from the readers, never from typing (R111): read, reread in bands, crossread; an agent's file only "
               "rebuilds structure around the readers' figures"),
              (re.compile(r"\b(look|view|check)\b.{0,30}\b(first|yourself|by eye)\b", re.I),
               "readers first, your eyes last (R108): read, crossread, then a picture only where readers still disagree")]


# a line that already says the rule, or uses 'typed' for something else (an element typed as one, a region-typed table), is no old advice
NOT_ADVICE = re.compile(r"\b(do not|don't|never|no longer|not)\b[^.;]{0,30}\b(re)?(typ|transcri|look|view)|typed as\b|-typed\b|\btype[ds]? (of|as)\b", re.I)


def _superseded(line: str) -> str:
    if NOT_ADVICE.search(line):
        return ""
    for rx, rule in SUPERSEDED:
        if rx.search(line):
            return f"\n         [superseded: {rule}]"
    return ""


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
            for line in b.read_text(encoding="utf-8").splitlines():
                if line.startswith("- ") and (not rx or rx.search(line)):
                    hits.append(f"  brief  {line[2:220]}")
        e = d.parent / "method" / "experiments.toml"
        if e.exists():
            try:
                exps = tomllib.loads(e.read_text(encoding="utf-8"))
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
                say(h + _superseded(h))
            if len(hits) > a.limit:
                say(f"  … {len(hits) - a.limit} more (narrow the pattern, or --limit)")
            n += len(hits)
    say(f"{n} lessons and trial results" + (f" matching '{a.pattern}'" if a.pattern else "") + ". Each was learned on one book: test it on yours before adopting it.")


def _append_toml(target: Path, text: str) -> None:
    """Append TOML to a method file under a lock, and only if the whole file still parses afterwards."""
    import tomllib
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "a+", encoding="utf-8") as f:
        filelock.lock(f)
        f.seek(0)
        before = f.read()
        after = before.rstrip() + "\n\n" + text.strip() + "\n"
        try:
            tomllib.loads(after)
        except tomllib.TOMLDecodeError as e:
            raise DigaError(f"not appended: the file would not parse ({e}); a table name may already exist, or the text is not TOML")
        f.seek(0)
        f.truncate()
        f.write(after)


def cmd_record(a):
    """Append to one of a book's method files without losing another agent's edit: under a lock,
    and only if the whole file still parses afterwards."""
    slug = lib.source(a.source)["slug"]
    rel = re.sub(rf"^(?:.*?/)?(?:library/)?sources/{re.escape(slug)}/", "", a.file)     # a repo path (library/sources/<book>/method/x.toml) names the same file
    if Path(rel).is_absolute():
        raise DigaError(f"{a.file} is outside {slug}'s folder: give a path inside it, e.g. method/experiments.toml")
    a.file = rel
    target = lib.source_dir(slug) / a.file
    if target.suffix != ".toml" or ".." in a.file:
        raise DigaError("records go to a .toml file inside the source folder, e.g. method/experiments.toml")
    text = Path(a.text_file).read_text(encoding="utf-8") if a.text_file else a.text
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
        raise DigaError("--why \"…\" says what the lines are and where they are held, or why they are not content (at least a sentence)")
    pages = []
    for part in re.split(r"[,\s]+", a.pages.strip()):
        m = re.fullmatch(r"(?:pdf|p)?(\d+)(?:[-–](\d+))?", part)
        if not m:
            raise DigaError(f"pages '{a.pages}': give pdf pages as 362 or 362,363 or 350-353")
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        pages += list(range(lo, hi + 1))
    n = lib.source(slug).get("pdf_pages")
    bad = [p for p in pages if p < 1 or (n and p > n)]
    if bad:
        raise DigaError(f"pdf pages {bad} are outside the book ({n} pages)")
    pages = sorted(set(pages))
    spec = ", ".join(map(str, pages)) if len(pages) < 6 or pages != list(range(pages[0], pages[-1] + 1)) else f"{pages[0]}-{pages[-1]}"
    target = lib.source_dir(slug) / "method" / "left-out.toml"
    name = f"left_out_pdf_{re.sub(r'[^0-9]+', '_', spec).strip('_')}"
    import tomllib
    have = tomllib.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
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


def cmd_relay(a):
    from . import relay
    if a.action in ("serve", "key", "install") and os.environ.get("DIGA_RUN"):
        raise DigaError(f"dig-a relay {a.action} is the maintainer's: not inside a harness run (the relay is already the way to the gateway)")
    if a.action == "serve":
        return relay.serve(say)
    if a.action == "install":
        relay.install(say)
        return
    if a.action == "key":
        s = relay.settings()
        if a.stdin:
            where, key = "standard input", sys.stdin.readline().strip()
        else:
            got = relay.key_from_env()
            if not got:
                raise DigaError(f"no key in the environment ({', '.join(s['key_env'])}): pass it on standard input with --stdin")
            where, key = got
        if not key:
            raise DigaError("the key is empty")
        path = relay.store_key(key, s["key_file"])
        return say(f"the gateway's key (from {where}) is in {path}, mode 600; only `dig-a relay serve` reads it. Runs start without "
                   f"{', '.join(sorted(relay.key_names()))} in their environment.")
    relay.report([int(m) for m in a.minutes], say)


def cmd_library(a):
    """The library's shared copy (docs/library.md): push or pull books as archives; list what is shared."""
    from . import libsync
    if a.action != "list" and os.environ.get("DIGA_RUN"):
        raise DigaError("dig-a library push and pull replace whole books: not inside a harness run (the coordinator or the maintainer runs them)")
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
            raise DigaError("name the books to push (dig-a library push BOOK ...), or --shared")
        libsync.push(books, a.at, by=a.by or "", force=a.force, say=say)
        return 0
    if a.action == "pull":
        if a.shared:
            libsync.pull_shared(a.at, say=say)
        if a.books or not a.shared:
            libsync.pull(a.books, a.at, force=a.force, say=say)
        return 0
    raise DigaError("push, pull or list")


def cmd_publish(a):
    """The viewer online (R31, docs/online.md): a static site, its function, and the image tree for a Nextcloud folder."""
    from . import online
    books = online.parse_books(a.books)
    if not books:
        raise DigaError("no book with anything read to publish")
    store = rec = None
    if a.live:          # R100: pull what the reviewers wrote online, then publish, deploy and push the store, in one go
        from . import live
        if not a.r2_bucket:
            raise DigaError("--live needs the store: --r2-bucket BUCKET")
        site = Path(a.out) / "site"
        if not site.is_dir():
            raise DigaError(f"{site} does not exist yet: publish once without --live and deploy it by hand (docs/online.md)")
        store = live.R2(a.r2_bucket, site)
        if a.store_only:            # the build and deploy are done: only the store push, made again (no import, no build)
            listed = store.list()
            cloud = Path(a.out) / "cloud"
            if not cloud.is_dir():
                raise DigaError(f"{cloud} does not exist: --store-only pushes a store tree built before (publish once first)")
            only = live.only_online_in_built(store, cloud, listed, list(books), say=say)
            live.upload(store, cloud, listed, only, say=say, dry=a.dry_run)
            return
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
        try:
            store.refresh()             # the build can outlast the login token read before it
            live.upload(store, Path(a.out) / "cloud", rec["listed"], rec["only_online"], say=say)
        except Exception as e:          # noqa: BLE001  (the build and deploy stand: only the push is made again)
            raise DigaError(f"the site is built and deployed, but the store push failed ({str(e)[:300]}): push it alone, without the "
                             f"build: dig-a publish {a.out} --live --store-only --r2-bucket {a.r2_bucket}"
                             + (f" --books {' '.join(a.books)}" if a.books else "")) from e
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
            raise DigaError("name a user: lower case letters, digits, . _ - (up to 32)")
        pw = a.password or secrets.token_urlsafe(15)
        say(f"{a.name}:{online.hash_password(pw)}")
        if not a.password:          # on stderr, so `>> users.txt` keeps only the line the function reads
            print(f"# password for {a.name} (give it to them; it is not kept anywhere): {pw}", file=sys.stderr)
        return
    if a.action == "secret":
        say(secrets.token_urlsafe(36))
        return
    if bool(a.source_dir) == bool(a.webdav):
        raise DigaError("say where the review files are: --from DIR (a copy of the Nextcloud folder) or --webdav URL")
    store = online.Store(a.source_dir, a.webdav)
    slugs = [lib.source(s)["slug"] for s in a.books] if a.books else None
    n = online.pull(store, slugs, by=lib.who(a.by) if (a.by or os.environ.get("DIGA_BY")) else "dig-a reviews pull", dry=a.dry_run, say=say)
    say(f"{'would import' if a.dry_run else 'imported'}: {n['comments']} comments, {n['fixes']} proposed fixes, {n['doubts']} doubts raised, "
        f"{n['events']} answers/edits/sends, {n['settled']} figures settled, {n['cancelled']} settles taken back, {n['skipped']} skipped (recorded with the reason), {n['waiting']} waiting, {n['already']} imported before")


def _queue_reach_step(slug: str, cid: str, by) -> None:
    """R127: an answer (or cause, or reach) just recorded: the step its reach leaves is queued now, and said."""
    from . import reachsteps as RS
    q = RS.after_answer(slug, cid, by=os.environ.get("DIGA_BY") or by)
    if q:
        it = RS.item_of(slug, cid)
        say(f"{cid}: reach {q['reach']}: " + (RS._state_text(it, slug) if it else "queued"))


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
        raise DigaError("name a book (only --queued, --uncaused and --work look at every book)")
    slug = lib.source(a.source)["slug"]
    if getattr(a, "send", None):          # R63: (again) to agents; clears "needs the coordinator"; the maintainer's OK of an online send
        if os.environ.get("DIGA_RUN"):
            raise DigaError("a run does not send comments to agents: answer them, and say in the report what should run next")
        try:
            c = viewer.answer_comment(slug, a.send, None, lib.who(a.by), "send")
        except viewer.Bad as e:
            raise lib.DigaError(str(e))
        say(f"{c['id']} sent to agents: the comments worker takes it with the book's next comments run")
        return
    if getattr(a, "queue_step", None):     # R127: queue (again) the step an answered comment's reach leaves; a backfill or after a failed step
        from . import harness as H, reachsteps as RS
        if os.environ.get("DIGA_RUN"):
            raise DigaError("a run does not queue steps by hand: an answer with --reach book or project queues one by itself")
        r = H.comment_reach(slug, a.queue_step)
        if r.get("reach") not in RS.REACHES:
            raise DigaError(f"{a.queue_step}: its reach is {r.get('reach') or 'not recorded'}: a step is queued for a reach of book or project "
                             f"(dig-a comments {slug} --cause-of {a.queue_step} --reach book --elsewhere N)")
        q = RS.queue(slug, a.queue_step, r["reach"], elsewhere=r.get("elsewhere"), by=lib.who(a.by), again=True)
        it = RS.item_of(slug, a.queue_step)
        say(f"{a.queue_step}: " + ("queued: " if q else "already queued or running: ") + RS._state_text(it, slug))
        return
    try:
        if getattr(a, "cause_of", None):     # R34: give an answered comment its cause, without writing to the reviewer again
            from . import harness as H
            if getattr(a, "reach", None) and not (a.cause or a.no_error):     # R44: only the reach, for a cause already recorded
                H.record_reach(slug, a.cause_of, a.reach, a.by, elsewhere=getattr(a, "elsewhere", None))
                say(f"{a.cause_of}: reach recorded: {a.reach}" + (f", on {a.elsewhere} other pages" if getattr(a, "elsewhere", None) is not None else ""))
                _queue_reach_step(slug, a.cause_of, a.by)
                return
            if a.cause:
                cs = H.complaints(slug)
                bad = [x for x in a.cause.replace(",", " ").split() if x not in cs]
                if bad:
                    raise DigaError(f"no complaint {', '.join(bad)} in {slug}")
                cause = {"complaint": a.cause.replace(",", " ").split()}
            elif a.no_error:
                cause = {"no_error": a.no_error}
            else:
                raise DigaError("--cause-of needs --cause cNNN (the complaint filed for it) or --no-error \"why\"")
            viewer.answer_comment(slug, a.cause_of, None, lib.who(a.by), "cause", cause)
            if getattr(a, "reach", None):
                H.record_reach(slug, a.cause_of, a.reach, a.by, elsewhere=getattr(a, "elsewhere", None))
            say(f"{a.cause_of}: cause recorded: " + (f"complaint {', '.join(cause['complaint'])}" if cause.get("complaint") else f"no error ({cause['no_error']})"))
            _queue_reach_step(slug, a.cause_of, a.by)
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
                    raise DigaError(f"no complaint {', '.join(bad)} in {slug}: file it first (dig-a complaints {slug} --file UNIT --text \"comment {a.answer}: …\")")
                cause = {"complaint": a.cause.replace(",", " ").split()}
            elif a.no_error:
                cause = {"no_error": a.no_error}
            elif named:
                cause = {"complaint": named}
            else:
                raise DigaError(f"{a.answer}: say what caused it. If the reviewer found a real error, the checks missed it: file why "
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
            _queue_reach_step(slug, a.answer, a.by)
            return
        cs = viewer.comments(slug, a.page, open_only=not a.all)
    except viewer.Bad as e:
        raise lib.DigaError(str(e))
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
    if out.is_dir():        # --out names the table's file; its status and json files go beside it
        raise DigaError(f"--out {a.out} is a folder: name the file the table is written to (e.g. --out {out / (el.ref.element + '.csv')}); "
                         "its status file is written beside it")
    out.parent.mkdir(parents=True, exist_ok=True)
    from . import settles
    from .element import with_restored
    shown = with_restored(st, el)          # R92: a cell other print settles is exported with its value; the status says what the print shows
    from . import repeats
    shown = {**shown, **{k: v for k, v in repeats.with_values(shown, el).items() if k in ("rows", "repeated")}}   # R94: a repeat mark, with the value it stands for
    from . import legend as G
    lg = G.for_export(el, st, numfmt.of(el.ref.slug, el.ref))
    if lg:
        shown = {**shown, "rows": _legend_numbers(shown, st, lg)}
        out.write_text(_with_marks_column(_tidy_csv(shown, pinned), pinned, lg), encoding="utf-8")
    else:
        out.write_text(_tidy_csv(shown, pinned), encoding="utf-8")
    side = pin.load(el, st) if ref.version is None else None
    if side and side["stale"]:
        side = None
    boxes = {(c["row"], c["col"]): c for c in side["cells"]} if side else {}
    status_rows = [["_ref", "column", "status", "_box", "_box_how"]]       # _box: x0 y0 x1 y1 in permille of the page, where pinned (dig-a pin)
    last_fix = {(e["row"], e["col"]): e for e in el.events() if e["event"] == "correct" and e.get("row") and e.get("col")} if ref.version is None else {}
    from . import limits as LM
    under = LM.cells_of(el, st) if ref.version is None else {}
    for rid in st["rows"]:
        for c in [x["id"] for x in st["columns"]]:
            iss = [i for i in st["issues"].values() if i.get("row") == rid and i.get("col") == c]
            rep = shown["repeated"].get((rid, c)) if (rid, c) not in shown["restored"] and not any(i["open"] for i in iss) else None
            lim = under.get((rid, c))
            if lim and LM.held(st["rows"][rid].get(c)) and (rid, c) not in shown["restored"]:      # R129.5: what the scan lost, said once
                status = (f"lost from the scan ({lim['why']}; limit {lim['id']} of the source, {LM.say_pages(lim['pages'])}): holds only what "
                          f"is printed, '?' for a character lost; still visible: {lim['what']}")
            elif rep:          # a cell other print settles, or one with an open doubt, says that first
                status = (f"mark '{rep['mark']}' in the print: nothing / not there in this book's figures (source.json figure_marks): exported as printed" if rep.get("nothing")
                          else f"mark '{rep['mark']}' in the print: stands for this value, says {rep['said']}" if rep.get("said")
                          else f"repeat mark '{rep['mark']}' in the print: " + ("read against the value of " if rep.get("part") else "the value of ") + rep["from"] if rep["from"]
                          else f"repeat mark '{rep['mark']}' in the print at the top of the table: the value of {rep['far']}, where it goes on from ({rep['how']})" if rep.get("far")
                          else f"repeat mark '{rep['mark']}' in the print, written as a word in a column of figures: no value read (a cell out of its column?): exported as printed" if rep.get("under") == "figures"
                          else f"repeat mark '{rep['mark']}' in the print, written as a word under a figure: not read as that figure (a cell out of its column?): exported as printed" if rep.get("under")
                          else f"repeat mark '{rep['mark']}' in the print, not settled (it may stand for " + " or ".join(repr(e) for e in rep["either"]) + "): exported as printed" if rep.get("either")
                          else f"repeat mark '{rep['mark']}' in the print with nothing it can be read against in this table, nor a table it is known to go on from: exported as printed")
            elif (rid, c) in shown["restored"]:
                cl = shown["restored"][(rid, c)]["settles"]
                kinds = {x.get("kind") == "person" for x in cl}
                rq = "R155" if any(x.get("kind") == "person" and x.get("untold") for x in cl) else "R138"
                status = ((f"{settles.stated(cl)} ({rq}; the print shows '{shown['printed'][(rid, c)]}'): " if settles.stated(cl) else
                           f"restored from evidence dig-a checked and by a person who read the print (R82, R122; the print shows "
                           f"'{shown['printed'][(rid, c)]}'): " if kinds == {True, False} else
                           f"restored by a person who read the print (R122; the print shows '{shown['printed'][(rid, c)]}'): "
                           if True in kinds else
                           f"restored from evidence dig-a checked (the print shows '{shown['printed'][(rid, c)]}'): ")
                          + "; ".join(settles.say(x) for x in cl))
            elif any(i["open"] for i in iss):
                sug = next((str(i["use"]) for i in iss if i["open"] and i.get("use") not in (None, "")), None)
                low = next((i for i in iss if i["open"] and is_low(i)), None)          # R123.4: a reviewer's answer they are not sure of
                was = ((low or {}).get("detail") or {}).get("held_before") if low else None
                if was is not None:    # a low-confidence fix: the cell holds the reviewer's unsure correction, not the print as read
                    status = (f"open doubt: holds a reviewer's unsure correction ({reviewer_words(low.get('decided_by') or low.get('by'))}, "
                              f"low confidence); it held '{was}' before")
                else:
                    status = "open doubt" + (f" (suggested: {sug}; no evidence checked, the cell is exported as printed)" if sug
                                             else " (suggestion given)" if any(i.get("decision") for i in iss if i["open"]) else "") + (
                        f" (a reviewer's low-confidence reading, {reviewer_words(low.get('decided_by') or low.get('by'))}: a candidate, not evidence)" if low else "")
            elif (rid, c) in st["corrected"]:
                status = correction_status(last_fix.get((rid, c)))
            elif iss:
                status = "doubted, then confirmed as printed"
            else:
                status = "as read"
            pb = boxes.get((rid, c))
            status_rows.append([f"{pinned}/{rid}", c, status, " ".join(f"{v:.1f}" for v in pb["box"]) if pb else "", (pb["how"] if pb else "")]
                               + (_legend_status(st, lg, rid, c) if lg else []))
    if lg:
        status_rows[0] += ["printed", "mark", "means", "words", "legend"]
    import csv as _csv
    with open(str(out) + ".status.csv", "w", newline="", encoding="utf-8") as f:
        _csv.writer(f).writerows(status_rows)
    s = lib.source(ref.slug)
    lib.write_json(Path(str(out) + ".diga.json"), {
        "element": str(el.ref), "version": st["version"], "source_sha256": s["sha256"], "base_reading": st["base"],
        "pdf_page": el.ref.page, "printed_page": printed_label(ref.slug, el.ref.page), "exported": lib.now(),
        "open_issues_at_export": sorted(i["id"] for i in st["issues"].values() if i["open"]),
        **({"limits": LM.for_export(ref.slug, el.ref.page)} if under else {}),
        **({"legend": [e.view() for e in lg["in_force"]],
            "marks": {f"{r}/{c}": [m.view() for m in ms] for (r, c), ms in lg["meanings"].items()}} if lg else {}),
        "pin": ({"version": side["version"], "engines": side["engines"], "skew": side["skew"], "pitch": side["pitch"], "counts": side["counts"],
                 "note": "each cell's _box in the .status.csv is where it is printed on the page (permille); a place to look, not proof"} if side else None),
        "how_to_trace": "each row's _ref plus '/<column>' names a cell: dig-a trace <_ref>/<column>",
        "forms": {"csv": f"{out.name}: derived (tidy): one line per row, one column per leaf; the printed header, row roles and spans are not in it"
                         + (" except as the marker columns _role (recorded roles) and _spans (a value printed across columns: written once, in the "
                            "column the grid holds it in, and NOT a value of that column alone)" if structure.has_structure(st) else "")
                         + ("; a figure printed once for several lines (faithful.holds) is blank in its column on the line it is stored on "
                            "and given in _held with the lines it is printed for ('COL=VALUE for rA..rB'); the other lines say 'COL @rNNN'"
                            if st.get("holds") else "")
                         + ("; a line with role head (column heads printed in the body) is not a line of it: the lines under it carry its _ref "
                            "as _head and its texts as _heads, their column heads" if structure.head_rows(st) else ""),
                  "faithful": "this file, under 'faithful': the table as printed (header cells and tree, row roles, spans). Tidy tables for use "
                              "are a later, separate step with its own provenance (docs/faithful.md)"},
        "faithful": structure.faithful(st)})
    say(f"wrote {out} ({len(st['rows'])} rows), {out}.diga.json and {out}.status.csv (how each cell was settled)",
        f"  every row carries _ref = {pinned}/<row>; a cell is <_ref>/<column>. Later: dig-a stale {out}")


def reconciled_words(ev: dict) -> str:
    """A correction made with no look, in words: who read the value, the sum that closes only with it."""
    fams = ev.get("families") or []
    return ((f"reconciled: read so by {', '.join(fams)}" if fams else "reconciled: read so by a reading") + f"; the sum {ev.get('relation')} closes only with it"
            + (f"; accepted against {'; '.join(ev.get('against') or [])}, because {ev['because']}" if ev.get("because") else ""))


def correction_status(e: dict | None) -> str:
    """The export's status of a corrected cell, by what its last correction rests on: a look, a vote of readings, or reconciling."""
    ev = (e or {}).get("evidence") or {}
    if e is None or str(e.get("seen") or "").strip() or ev.get("crop") or ev.get("basis") in ("move", "slip"):
        return "corrected after a look at the page"
    if ev.get("basis") == "reconciled":
        return f"corrected with no look, {reconciled_words(ev)}"
    if ev.get("basis") == "vote":
        return "corrected by a vote of the readings, not looked at"
    return "corrected"


def _legend_numbers(shown: dict, st: dict, lg: dict) -> dict:
    from . import legend as G
    rows = {r: dict(c) for r, c in shown["rows"].items()}
    for (r, c), n in lg["numbers"].items():
        if r in rows and rows[r].get(c) == st["rows"][r].get(c):
            rows[r][c] = G.say_number(n)
    return rows


def _with_marks_column(text: str, pinned: str, lg: dict) -> str:
    import csv as _csv
    import io as _io
    from . import legend as G
    per_row: dict = {}
    for (r, c), ms in lg["meanings"].items():
        per_row.setdefault(f"{pinned}/{r}", []).append(f"{c}: {G.say_marks(ms)}")
    rows = list(_csv.reader(_io.StringIO(text)))
    buf = _io.StringIO()
    w = _csv.writer(buf, lineterminator="\n")
    for i, row in enumerate(rows):
        w.writerow(row + (["_marks"] if i == 0 else ["; ".join(per_row.get(row[0], []))]))
    return buf.getvalue()


def _legend_status(st: dict, lg: dict, rid: str, c: str) -> list[str]:
    ms = lg["meanings"].get((rid, c))
    if not ms:
        return ["", "", "", "", ""]
    by_id = lg["by_id"]
    means = "; ".join(("/".join(m.kinds) if m.kinds else "explained nowhere") + (" (inferred)" if m.basis == "shown" else "") for m in ms)
    words = " | ".join(m.inferred or m.words or (by_id[m.entry].looked and f"looked: {by_id[m.entry].looked}") or "" for m in ms)
    where = " | ".join(f"{m.entry} " + ("no printed line: shown by the book's sums" if m.basis == "shown" else m.at or "no place: explained nowhere")
                       + (f" (from the edition {m.edition})" if m.edition else "") for m in ms)
    return [str(st["rows"][rid].get(c) or ""), " ".join(m.mark for m in ms), means, words, where]


def _tidy_csv(st: dict, pinned: str) -> str:
    """The flat CSV of an export: derived (tidy). With a recorded structure it carries two marker columns: _role (the recorded
    role, blank where none is recorded) and _spans ('cg_brut..cg_net centre @cg_brut': the value written once in the @ column is
    printed across those columns, not resolved to one; '… rows r007..r009': printed once for those lines; 'total under r007' on
    a line below: its blank cell is covered by the value held on r007). A line with role head (column heads printed in the body)
    is no data record: it is left out, and each line under it, down to the next head line, carries _head (the head line's _ref)
    and _heads ('c01=1933-34; c02=1934-35': its texts, the column heads of that line). A figure printed once for several lines and
    held for them (dig-a brace … --figure) is no figure of the line it is stored on: its column is blank there and _held carries it
    ('moy=2,205,264 for r001..r006', ' of r007,r014' where the print says the lines it is taken over); each other line it is printed for
    says 'moy @r006' (_ref/moy of that line traces it)."""
    if not structure.has_structure(st):
        return to_csv(st, pinned)
    import csv as _csv
    import io as _io
    buf = _io.StringIO()
    w = _csv.writer(buf, lineterminator="\n")
    cols = [c["id"] for c in st["columns"]]
    up = structure.under_head(st)          # a head line printed in the body: no data record; the lines under it name it and carry its texts
    got = structure.gathers(st)
    texts = set(structure.text_columns(st))
    named: dict = {}
    for g in sorted(got, key=lambda g: -len(g["applies"])):
        said = [f"{p['col'] or 'margin'}={p.get('text') or p.get('value')}" for p in g["points"]
                if p["kind"] == "label" or p in structure.word_points(st, g, texts)]
        for r in g["applies"] if said else []:
            named.setdefault(r, []).extend(said)
    labs = bool(named)
    held = structure.held_for(st)
    w.writerow(["_ref"] + cols + ["_role", "_spans"] + (["_head", "_heads"] if up else []) + (["_labels"] if labs else [])
               + (["_held"] if held else []))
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
        lab = ["; ".join(named.get(rid, []))] if labs else []
        mine = {c: h for (r, c), h in held.items() if r == rid}
        hel = ["; ".join((f"{c}={cells.get(c, '')} for {structure._ranges(h['rows'], st)}"
                          + (f" of {structure._ranges(h['of'], st)}" if h.get("of") else "")) if h["row"] == rid else f"{c} @{h['row']}"
                         for c, h in mine.items())] if held else []
        w.writerow([f"{pinned}/{rid}"] + [("" if c in mine and mine[c]["row"] == rid else cells.get(c, "")) for c in cols]
                   + [(role.get("role") or "") + (" wide" if role.get("wide") else ""), spans] + heads + lab + hel)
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
            raise DigaError("--apply needs --seen: what the page shows (one look at the page for the whole structure)")
        spec = structure.parse_structure(Path(a.apply).read_text(encoding="utf-8"), st)
        # all or none: check every line against the content before writing any event
        if spec["header"] is not None:
            bad = structure.check_header(spec["header"], st["columns"])
            if bad:
                raise DigaError("; ".join(bad))
        for rid, cols, align, anchor, down in spec["spans"]:
            if len(cols) < 2 and not down:
                raise DigaError(f"span {rid} {cols[0]}: a span covers two or more columns, or two or more lines ('through rNNN')")
            structure.span_anchor(st, rid, cols, anchor, down)
        for rid, col, rows, of in spec.get("holds") or []:
            if rid not in rows or len(rows) < 2:
                raise DigaError(f"figure {rid} {col}: the lines it is printed for are two or more, its own line among them")
            if not str(st["rows"][rid].get(col) or "").strip():
                raise DigaError(f"figure {rid} {col}: the cell is blank: a figure is held in the cell it is stored in")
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
        for rid, col, level in spec["indents"]:
            if (((st.get("indents") or {}).get(rid) or {}).get(col) or {}).get("level") != level:
                el.set_indent(rid, col, level, by, a.seen)
                n += 1
        for rid, last, reads in spec.get("wraps") or []:
            have = el.state()["wraps"].get(rid)
            if not (have and have["rows"][-1] == last and have.get("reads") == reads):
                el.set_wrap(rid, last, by, a.seen, reads=reads)
                n += 1
        for rid, rows in spec["unders"]:
            have = (el.state()["reaches"].get(rid) or {}).get("rows")
            if have != rows:
                el.set_reach(rid, rows, by, a.seen)
                n += 1
        todo = [(rid, last, None, label, col, "margin" if margin else "each") for rid, last, col, label, margin in spec.get("braces") or []]
        for rid, last, marks, label, col, place in todo + list(spec.get("gathers") or []):
            have = el.state()["gathers"].get(f"{rid}..{last}")
            lab = {"text": label, "col": None if place == "margin" else col, "place": place} if label else None
            if have and have.get("label") == lab and (marks is None or have.get("marks") == marks):
                continue
            el.set_gather(rid, last, by, a.seen, label=label, col=col, place=place,
                          marks=marks if marks is not None else (have or {}).get("marks"))
            n += 1
        for rid, col, rows, of in spec.get("holds") or []:
            have = el.state()["holds"].get(f"{rid}/{col}")
            if have and have["rows"] == rows and (have.get("of") or None) == of:
                continue
            el.set_hold(rid, col, rows, by, a.seen, of=of)
            n += 1
        for gid, last in spec.get("applies") or []:
            have = (el.state()["applies"].get(gid) or {}).get("rows") or []
            if have[-1:] != [last]:
                el.set_applies(gid, last, by, a.seen)
                n += 1
        st = el.state()
        if spec["header"] is not None:
            try:
                pin.refresh_header(el, st)
            except Exception:          # noqa: BLE001
                pass
        say(f"{el.ref}: {n} structure events written: {len(st['header'])} header cells, {len(st['roles'])} recorded roles, "
            f"{sum(len(v) for v in st['spans'].values())} spans. dig-a show {el.ref} prints the printed form; dig-a check uses them")
        return
    lines = structure.summary_lines(st)
    if not lines:
        say(f"{el.ref}: no printed structure recorded (header, roles, spans). dig-a structure {el.ref} --propose suggests one")
        for line in structure.printed_lines(st):
            say(line)
        return
    for problem in structure.check_header(st["header"], st["columns"]):
        say(f"# header: {problem}")
    for line in lines:
        say(line)
    for line in structure.printed_lines(st):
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
        raise DigaError("give the row: dig-a role SLUG/pN/ELEMENT/rNNN --as total")
    rows = list(el.state()["rows"])
    run = rows[rows.index(ref.row):rows.index(a.through) + 1] if a.through and ref.row in rows and a.through in rows else [ref.row]
    if a.through and len(run) == 1 and a.through != ref.row:
        raise DigaError(f"--through {a.through}: no such row after {ref.row}")
    role = None if a.role == "-" else a.role
    of = structure.rows_of(el.state(), a.of) if a.of else None
    for r in run:
        el.set_role(r, role, lib.who(a.by), a.wide, a.reason, of=of)
    say(f"{el.ref}: {len(run)} row{'s' if len(run) > 1 else ''} " + (f"recorded as {role}{' (label across the width)' if a.wide else ''}" if role else "with no recorded role (inferred again)")
        + (f", the mean of {len(of)} lines ({of[0]}..{of[-1]}): dig-a check checks it" if of else ""))


def cmd_span(a):
    ref = Ref.parse(a.ref)
    el = Element(ref).must_exist()
    if not (ref.row and ref.col):
        raise DigaError("give a cell: dig-a span SLUG/pN/ELEMENT/rNNN/FIRST --to LAST --seen …")
    by = lib.who(a.by)
    if a.clear:
        el.clear_span(ref.row, ref.col, by, a.seen, a.reason)
        say(f"{el.ref}/{ref.row}: span over {ref.col} cleared")
        return
    if not a.to and not a.down:
        raise DigaError("--to LAST: the last column the value is printed across; --down ROW: the last line it is printed down to")
    st = el.state()
    cols = structure.col_range(st["columns"], f"{ref.col}..{a.to or ref.col}")
    down = structure.rows_down(st, ref.row, a.down) if a.down else None
    ev = el.set_span(ref.row, cols, by, a.seen, structure.ALIGN.get((a.align or "").lower()), None, a.reason, down=down)
    say(f"{el.ref}/{ref.row}: one printed value '{el.state()['rows'][ref.row].get(ev['anchor'])}' across {structure.span_text(cols)}"
        + (f" and down through {down[-1]} ({len(down) + 1} lines)" if down else "")
        + f"{' (' + structure.ALIGN.get(a.align.lower(), a.align) + ')' if a.align else ''}, held in {ref.row}/{ev['anchor']}")


def cmd_legend(a):
    from . import legend as G
    ref = Ref.parse(a.source)
    slug = lib.source(ref.slug)["slug"]
    if a.drop:
        G.drop(slug, a.drop, a.reason or "", lib.who(a.by))
        say(f"{slug}: legend entry {a.drop} dropped")
        return
    if a.remeasure:
        G.remeasure(slug, a.remeasure, lib.who(a.by))
        e = {x.id: x for x in G.entries(slug)}[a.remeasure]
        say(f"{slug}: " + G.describe(e))
        return
    if a.add or a.nowhere or a.shown:
        mark = G.mark_of(a.mark or "", a.form)
        kinds = [k.strip() for x in (a.kind or []) for k in x.split(",") if k.strip()]
        scope = G.parse_scope(slug, a.scope, a.column)
        ev = G.add(slug, mark, a.words, kinds, a.at, a.through, scope, a.numbers, a.seen or "", lib.who(a.by),
                   looked=(a.looked or "") if a.nowhere else None, shown_by_sums=bool(a.shown))
        say(f"{slug}: " + G.describe(G.parse_entry(ev)))
        return
    if a.propose:
        got = G.propose(slug)
        if not got:
            say(f"{slug}: no line of the stored parts reads as a mark and its meaning; read the explanatory notes first "
                f"(dig-a find {slug} \"symbol|signes|signos|teekens\" --whole)")
        for x in got:
            done = " (in the legend)" if x["recorded"] else ""
            say(f"  {x['at'] or '-'}: {x['mark']!r}" + (f" {x['words']!r}" if x["words"] else "") + f"  [{x['from']}]{done}")
        for x in G.propose_sums(slug):
            say(f"  sums, {x['mark']} ({x['form']}){' (' + x['entry'] + ' says nothing explains it)' if x.get('entry') else ''}: {x['said']}; "
                + (f"they show it {x['shows']}" if x["shows"] else f"they do not settle it: {x['why']}"))
        say(f"  nothing written; each is the agent's to read on the page and add with dig-a legend {slug} --add --mark M --words "
            f"\"…\" --kind K --at SLUG/pN/ELEMENT/ROW; a meaning no line prints that the sums show: dig-a legend {slug} --shown --mark M "
            f"--kind K (it is measured again and refused where the sums do not settle it)")
        return
    ents = G.entries(slug)
    if not ref.element:
        if not ents:
            say(f"{slug}: no legend recorded (dig-a legend {slug} --propose lists candidates)")
        for e in ents:
            say("  " + G.describe(e))
        return
    el = Element(ref).must_exist()
    st = el.state()
    force = G.in_force(el, ents)
    say(f"{el.ref}: {len(force)} entries in force" + "".join(f"\n  {G.describe(e)}" for e in force.values()))
    by = {}
    for (r, c), xs in G.meanings(el, st, ents).items():
        for m in xs:
            by.setdefault(m.entry, []).append(f"{r}/{c}")
    for eid, cells in sorted(by.items()):
        say(f"  {eid} on {len(cells)} cells: {', '.join(cells[:6])}{' …' if len(cells) > 6 else ''}")
    for u in G.unexplained(el, st, ents):
        say(f"  not in the legend: {u['mark']} ({u['form']}) on {u['n']} cells: {', '.join(u['cells'][:6])}")
    for u in G.uncarried(el, st, ents):
        say(f"  {u['entry']} gives {u['mark']} a meaning here ({u['at']}) and no stored cell carries it: look at the print")


def cmd_limit(a):
    """R129.5: what the scan has lost, stated once for the book (src/diga/limits.py); with --forms, the held forms of its cells."""
    from . import limits as LM
    ref = Ref.parse(a.ref)
    slug = lib.source(ref.slug)["slug"]
    by = lib.who(a.by) if (a.pages or a.drop or a.forms or a.whole) else None
    if a.drop:
        if not a.reason:
            raise DigaError("--drop Lnnn --reason \"why the limit does not hold\"")
        LM.drop(slug, a.drop, a.reason, by)
        say(f"{slug}: limit {a.drop} dropped; the doubts on its cells wait for a look again")
        return
    if a.pages:
        if a.forms or a.whole:
            raise DigaError("state the limit first (--pages …), then give its cells' forms in another call (--forms, --whole)")
        total = lib.source(slug).get("pdf_pages")
        region = None
        if a.region:
            region = argforms.box_of(a.region, "--region")
            if len(region) != 4 or not (region[0] < region[2] and region[1] < region[3]):
                raise DigaError("--region x0,y0,x1,y1 in permille of the page (dig-a view shows them)")
        ev = LM.add(slug, LM.parse_pages(" ".join(a.pages), total), a.column, region, a.why or "", a.what or "", a.seen or "", by)
        lim = LM.limits(slug)[ev["id"]]
        say(f"{slug}: {LM.describe(lim)}")
        a.ref = slug
    lims = LM.limits(slug)
    if a.forms or a.whole:
        if not ref.element:
            raise DigaError("--forms / --whole name a table: dig-a limit SLUG/pN/ELEMENT --forms FILE")
        el = Element(ref).must_exist()
        st = el.state()
        under = LM.cells_of(el, st, lims)
        if not under:
            raise DigaError(f"no cell of {el.ref} is under a limit of {slug} (dig-a limit {slug} lists them)")
        if a.whole:
            if not a.seen:
                raise DigaError("--whole rNNN,… --seen \"what the print shows: the figures printed whole\"")
            rows = [r.strip() for r in a.whole.split(",") if r.strip()]
            got = {}
            for r in rows:
                hit = [(c, l) for (rr, c), l in under.items() if rr == r]
                if not hit:
                    raise DigaError(f"{el.ref}/{r} has no cell under a limit")
                for c, l in hit:
                    got.setdefault(l["id"], []).append((el.ref.page, el.ref.element, r, c))
            for lid, cells in got.items():
                LM.mark_whole(slug, lid, cells, a.seen, by)
            say(f"{el.ref}: {sum(len(v) for v in got.values())} cells under the limit said printed whole")
            return
        text = Path(a.forms).read_text(encoding="utf-8")
        todo, bad = [], []
        for ln in text.splitlines():
            ln = ln.split("#", 1)[0].strip()
            if not ln:
                continue
            m = re.fullmatch(r"(r\d+)(?:/(\S+))?\s+(\S.*)", ln)
            if not m:
                bad.append(f"'{ln}': a line is `rNNN FORM` (or rNNN/COLUMN FORM)")
                continue
            r, c, form = m.group(1), m.group(2), m.group(3).strip()
            cs = [cc for (rr, cc) in under if rr == r and (c is None or cc == c)]
            if len(cs) != 1:
                bad.append(f"{r}{'/' + c if c else ''}: {'no cell under a limit' if not cs else 'several columns under a limit: say rNNN/COLUMN'}")
                continue
            now = st["rows"][r].get(cs[0])
            why = LM.form_fits(form, now)
            if why:
                bad.append(f"{r}/{cs[0]} '{form}' for '{now}': {why}")
                continue
            if form != now:
                todo.append((r, cs[0], form, now, under[(r, cs[0])]))
        if bad:
            raise DigaError(f"{len(bad)} lines of {a.forms} refused, nothing written:\n  " + "\n  ".join(bad))
        for r, c, form, now, lim in todo:
            el.correct(r, c, form, by, f"held under the stated limit {lim['id']} of the source ({lim['why']}): the print shows only "
                       f"'{form}'", a.seen or form, None, now)
        say(f"{el.ref}: {len(todo)} cells held under the limit (each a '?' for a character the scan lost); "
            f"{len([1 for (r, c) in under if LM.held(el.state()['rows'][r].get(c))])} of {len(under)} cells under it hold only what is printed")
        return
    if not lims:
        say(f"{slug}: no limit of the source stated (dig-a limit {slug} --pages … --column … --why … --what … --seen …)")
        return
    pages = [ref.page] if ref.page else None
    for lim in lims.values():
        if pages and not set(pages) & set(lim["pages"]):
            continue
        say(LM.describe(lim) + f"  (by {lim['by']}, {lim['at'][:10]})")
        n_held = n_whole = 0
        for el in all_elements(slug, pages=set(lim["pages"]) & set(pages or lim["pages"])):
            if el.ref.page not in lim["pages"] or (pages and el.ref.page not in pages):
                continue
            try:
                st = el.state()
            except DigaError:
                continue
            if st.get("retired") or not st["base"]:
                continue
            under = {k: l for k, l in LM.cells_of(el, st, {lim["id"]: lim}).items()}
            n_held += sum(1 for (r, c) in under if LM.held(st["rows"][r].get(c)))
            wf = LM.whole_figures(el, st, {lim["id"]: lim})
            n_whole += len(wf)
            for r, c, v, _l in wf:
                say(f"    whole figure under the limit: {el.ref}/{r}/{c} '{v}' (a digit a reader completed? its form: --forms; printed "
                    f"whole: --whole {r})")
        say(f"  {n_held} cells hold only what is printed; {n_whole} hold a whole figure nobody said is printed whole")


def cmd_brace(a):
    ref = Ref.parse(a.ref)
    el = Element(ref).must_exist()
    if not ref.row:
        raise DigaError("give the first line the mark encloses: dig-a brace SLUG/pN/ELEMENT/rNNN --through rMMM --mark brace:COLUMN:right --seen …")
    by = lib.who(a.by)
    figures = [_held_cell(el, f) for f in a.figure or []]
    if a.of and not figures:
        raise DigaError("--of names the lines a figure at the mark's point is taken over: give the figure (--figure rNNN/COLUMN)")
    if a.clear and figures:
        for row, col in figures:
            el.set_hold(row, col, None, by, a.seen, reason=a.reason, clear=True)
            say(f"{el.ref}/{row}/{col}: no longer held for lines")
        return
    if a.clear:
        el.set_gather(ref.row, a.through, by, a.seen, reason=a.reason, clear=True)
        say(f"{el.ref}/{ref.row}: cleared")
        return
    st = el.state()
    ids = [c["id"] for c in st["columns"]]
    if figures:
        if not a.through:
            raise DigaError("--through rMMM: the last line the figure is printed for (the mark's lines)")
        rows = [ref.row] + structure.rows_down(st, ref.row, a.through)
        of = structure.rows_of(st, a.of) if a.of else None
        for row, col in figures:                 # all or none: each is checked before any is written
            if row not in rows:
                raise DigaError(f"{row}/{col} is stored on a line the mark does not enclose ({rows[0]}..{rows[-1]}): store it on the line it "
                                 "stands level with, or the one above where it stands between two (dig-a move), then hold it")
            if not str(st["rows"][row].get(col) or "").strip():
                raise DigaError(f"{row}/{col} is blank: the figure is held in the cell it is stored in (dig-a move it there first)")
        for row, col in figures:
            el.set_hold(row, col, rows, by, a.seen, of=of, reason=a.reason)
        if a.mark is None and not a.label:
            st = el.state()
            for row, col in figures:
                h = structure.held_for(st)[(row, col)]
                say(f"{el.ref}/{row}/{col}: '{h['value']}' printed once for {structure._ranges(h['rows'], st)}"
                    + (f", taken over {structure._ranges(h['of'], st)}" if h.get("of") else "")
                    + ": kept in this cell, no figure of this line's own (the export gives it in _held; checks read it for the lines together)")
            return
    if a.into and a.margin:
        raise DigaError("--in COLUMN or --margin: the label stands in one column of the table, or outside them all")
    place = "in" if a.into else "margin" if a.margin else "each" if a.label else None
    col = None
    if a.into:
        col = structure.resolve_column(a.into, st["columns"])
        if col is None:
            raise DigaError(f"--in {a.into}: no such column ({', '.join(ids)})")
    elif place == "each":
        col = ref.col or next((c["id"] for c in st["columns"] if checks._carries_words(st, c["id"], numfmt.of(ref.slug))), ids[0])
    marks = structure.parse_marks(a.mark, ids)
    if a.out_of:
        oc = structure.resolve_column(a.out_of, st["columns"])
        if oc is None:
            raise DigaError(f"--out-of {a.out_of}: no such column ({', '.join(ids)})")
        typed = str(st["rows"][ref.row].get(oc) or "").strip()
        if not typed or (a.label and a.label.strip() != typed):
            raise DigaError(f"--out-of {oc}: {ref.row}/{oc} holds {typed!r}, not the label {a.label!r}: --out-of moves a label typed in a "
                             "cell of the first line out of the grid to the mark's point")
        if not (a.into or a.margin):
            raise DigaError("--out-of needs where the label is printed: --in COLUMN or --margin")
        a.label = typed
        st0 = el.state()
        side0 = pin.load(el, st0) if pin.sidecar_path(el).exists() else None
        had = next((c.get("box") for c in (side0 or {}).get("cells") or [] if (c["row"], c["col"]) == (ref.row, oc) and c.get("box")
                    and not side0.get("stale")), None)
        if any(oc in x["cols"] for x in st0["spans"].get(ref.row, [])):
            el.clear_span(ref.row, oc, by, a.seen, a.reason)
        el.correct(ref.row, oc, "", by, f"the label '{typed}' is printed at a mark's point, "
                   + ("in the margin" if place == "margin" else f"in the {col} column") + ": it is held by the mark's record", a.seen)
    el.set_gather(ref.row, a.through, by, a.seen, label=a.label, col=col, place=place, marks=marks, reason=a.reason)
    if a.out_of and had:
        pin.set_agent_box(el, ref.row, pin.LABEL_KEY + f"{ref.row}..{a.through}", had, by, src="cell", note=f"the box of {ref.row}/{oc}")
    st = el.state()
    g = next(x for x in structure.gathers(st) if x["id"] == f"{ref.row}..{a.through}")
    pts = "; ".join((f"'{p['text']}' printed " + ("in the margin" if p["place"] == "margin" else f"in {p['col']}" + (" (each line holds it whole)" if p["place"] == "each" else "")))
                    if p["kind"] == "label" else f"'{p['value']}' held in {p['row']}/{p['col']}" for p in g["points"]) or "nothing"
    say(f"{el.ref}: {g['id']} ({len(g['rows'])} lines): "
        + ("printed with no mark" if g["marks"] == [] else "mark not said" if g["marks"] is None else ", ".join(structure.format_mark(m) for m in g["marks"]))
        + f"; at its point: {pts}" + (f"; inside {g['in']}" if g.get("in") else ""))
    if place == "each":
        lack = [f for f in checks.brace_cells(st, numfmt.of(ref.slug)) if f["row"] in g["rows"]]
        for f in lack:
            say(f"  {f['row']}: '{f['text']}': {f['kind']}: write the label whole, with --seen (dig-a fix {el.ref}/{f['row']}/{f['col']} --to \"…\")")


def _held_cell(el, spec: str) -> tuple[str, str]:
    """'rNNN/COLUMN' (a cell of the element) -> (row, column id)."""
    row, _, col = str(spec).strip().partition("/")
    st = el.state()
    c = structure.resolve_column(col, st["columns"]) if col else None
    if row not in st["rows"] or c is None:
        raise DigaError(f"--figure {spec}: a cell of {el.ref} as rNNN/COLUMN (its columns: {', '.join(x['id'] for x in st['columns'])})")
    return row, c


def _group_words(x: dict) -> str:
    return ", ".join(f"{p['col'] or 'margin'} '{p['text']}'" for p in x["points"])


def cmd_applies(a):
    ref = Ref.parse(a.ref)
    el = Element(ref).must_exist()
    if a.gather or a.accept:
        if not a.seen:
            raise DigaError("--seen: what the page shows (the label, its brace, and the lines printed for it after its own)")
        by = lib.who(a.by)
        if a.gather:
            gid = a.gather.strip()
            if a.clear:
                el.set_applies(gid, None, by, a.seen, clear=True)
                say(f"{el.ref}: {gid}: cleared, it applies to the lines it is printed beside")
                return
            if not a.through:
                raise DigaError("--through rNNN: the last line the label applies to (its own last line where it applies to those alone)")
            el.set_applies(gid, a.through, by, a.seen)
        else:
            st = el.state()
            todo = structure.groups_open(st, numfmt.of(ref.slug))
            want = None if a.accept.strip() == "all" else {x.strip() for x in a.accept.split(",") if x.strip()}
            missing = sorted((want or set()) - {x["gather"] for x in todo})
            if missing:
                raise DigaError(f"--accept {', '.join(missing)}: no open proposal of that group (dig-a applies {el.ref} lists them)")
            for x in todo:
                if want is None or x["gather"] in want:
                    el.set_applies(x["gather"], x["proposed"][-1], by, a.seen)
    st = el.state()
    got = structure.groups(st, numfmt.of(ref.slug))
    if not got:
        say(f"{el.ref}: no label is printed once for several lines here")
        return
    opened = structure.open_of(got)
    rec = [x for x in got if x["how"] == "recorded"]
    kept = [x for x in got if x["how"] != "recorded" and (x.get("page") or x.get("crosses"))]
    say(f"{el.ref}: {len(got)} labels printed once for several lines; {len(rec)} recorded with the lines they apply to; {len(opened)} "
        "proposed to apply to lines after those they are printed beside (the evidence below; the page says)"
        + (f"; {len(kept)} kept short of what the page gives, as more would cut through another label's lines" if kept else ""))
    for x in got:
        if x not in opened and x not in kept and not a.all:
            continue
        p, q = x["printed"], x["proposed"]
        head = f"{x['gather']} {_group_words(x)}: printed beside {p[0]}..{p[-1]}"
        if x["how"] == "recorded":
            head += f"; recorded: applies to {x['applies'][0]}..{x['applies'][-1]}"
        say(head + (f"; proposed {q[0]}..{q[-1]}" if len(q) > len(p) else "; nothing proposed") + f" (it stops at {x['stop']})"
            + (f"; the page alone would give {x['page'][0]}..{x['page'][-1]}" if x.get("page") else ""))
        if x.get("crosses"):
            say(f"    the lines it is printed beside cut through another label's: one of the two is recorded over the wrong lines; look at "
                f"the print and record the brace or span again (dig-a structure {el.ref} lists them)")
        for ln in x["lines"]:
            say(f"    {ln['row']} {ln['role']:<8} '{ln['label']}'"
                + (f"  the sum of the group's own lines in {ln['sum_of_group']} of {ln['columns']} columns" if (ln.get("sum_of_group") or 0) >= 2 else ""))
        for h in x["holds"]:
            say(f"    held: {h['row']}/{h['col']} '{h['value']}' for {structure._ranges(h['rows'], st)} of {','.join(h['of'])}")
        if x in opened:
            say(f"  dig-a applies {el.ref} --gather {x['gather']} --through {q[-1]} --seen \"…\"   (only the lines it is printed beside: "
                f"--through {p[-1]})")
    if opened:
        say(f"after a look at the page: dig-a applies {el.ref} --accept all --seen \"…\" records every proposal as listed; "
            "--accept ID,… some of them; --gather ID --through ROW another extent")


def cmd_wrap(a):
    ref = Ref.parse(a.ref)
    el = Element(ref).must_exist()
    if not ref.row:
        raise DigaError("give the name's first printed line: dig-a wrap SLUG/pN/ELEMENT/rNNN --through rMMM --seen …")
    by = lib.who(a.by)
    if a.clear:
        el.set_wrap(ref.row, None, by, a.seen, clear=True)
        say(f"{el.ref}/{ref.row}: cleared")
        return
    el.set_wrap(ref.row, a.through, by, a.seen, reads=a.reads)
    st = el.state()
    w = next(x for x in structure.wraps(st) if x["row"] == ref.row)
    say(f"{el.ref}: one name printed over {', '.join(w['rows'])}, figures on {w['figures']}"
        + (f", read as: {w['reads']}" if w["reads"] else ", how the lines read not said (--reads continues|part, after a look at the book)"))
    heads = [r for r in w["rows"] if r != w["figures"] and (st["roles"].get(r) or {}).get("role") in structure.HEADING]
    if heads:
        say(f"  {', '.join(heads)} recorded as a heading: a line of a name is none (dig-a role {el.ref}/{heads[0]} --as - …)")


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
            raise DigaError("--remove '^N = first..last' (the text may be left out)")
        el.header_cell(structure.parse_header_line(line, st["columns"]), by, remove=True, reason=a.reason)
    st = el.state()
    for line in sorted(structure.format_header_line(h) for h in st["header"]):
        say(line)
    say(f"# {len(st['header'])} header cells; dig-a show {el.ref} prints them over the columns")


def cmd_stale(a):
    worst = 0
    for f in a.files:
        side = lib.read_json(Path(str(f) + ".diga.json"))
        if side is None:
            say(f"{f}: no {f}.diga.json beside it, so its origin is unknown")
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
    L += ["", "## Notes", "", (sdir / "notes.md").read_text(encoding="utf-8").split("\n", 1)[-1].strip() or "none"]
    (sdir / "README.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    say(f"wrote {sdir / 'README.md'}")


# ---- command line ----------------------------------------------------------------

class OneBox(argparse._StoreAction):
    """--box: one region, as four numbers or region:N (`_box` reads it); argparse needs nargs='+' to take both forms."""


class OneBoxHelp(argparse.HelpFormatter):
    """Says --box takes one region: nargs='+' alone shows 'X0 Y0 X1 Y1 [X0 Y0 X1 Y1 ...]', which reads as several boxes (Indisch
    XII-1-a gave `read --box` two boxes and was refused)."""

    def _format_args(self, action, default_metavar):
        if isinstance(action, OneBox):
            return f"{action.metavar}|region:N"
        return super()._format_args(action, default_metavar)

_NUM = re.compile(r"-?\d+(?:\.\d+)?,?")


def _one_box(args: list[str]) -> list[str]:
    """`--box X0 Y0 X1 Y1 REF` (or `--box region:N REF`): the box takes the numbers that follow it (or its one region), and the REF
    after them stays the command's positional argument."""
    out, i = [], 0
    while i < len(args):
        t = args[i]
        if t == "--box" and i + 1 < len(args):
            n = next((k for k, x in enumerate(args[i + 1:]) if not _NUM.fullmatch(x)), len(args) - i - 1) or 1
            out.append("--box=" + " ".join(args[i + 1:i + 1 + n]))
            i += 1 + n
            continue
        out.append(t)
        i += 1
    return out


class Commands(argparse.ArgumentParser):

    def parse_args(self, args=None, namespace=None):
        a, extras = self.parse_known_args(_one_box(sys.argv[1:] if args is None else list(args)), namespace)
        sp = _sub_of(self, a)
        needs._SUBS.update(next(x for x in self._actions if isinstance(x, argparse._SubParsersAction)).choices)
        if extras:
            (sp or self).error("unrecognized arguments: " + " ".join(extras) + (f" ({needs.unknown(sp, extras)})" if sp else ""))
        return a

    def format_help(self):
        sub = next(a for a in self._actions if isinstance(a, argparse._SubParsersAction))
        lines = {c.dest: c.help for c in sub._choices_actions}
        return purpose.help_text(self.prog, self.description, {n: (sp.purpose, lines[n]) for n, sp in sub.choices.items()})


def _sub_of(p, a):
    act = next((x for x in p._actions if isinstance(x, argparse._SubParsersAction)), None)
    return act.choices.get(getattr(a, act.dest, None)) if act and act.dest != argparse.SUPPRESS else None


def parser() -> argparse.ArgumentParser:
    p = Commands(prog="dig-a", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True, parser_class=needs.Parser)

    def cmd(name, use, fn, help, *args, by=False):
        sp = sub.add_parser(name, help=help, formatter_class=OneBoxHelp)
        sp.purpose = use
        for flags, kw in args:
            sp.add_argument(*flags, **kw)
        if by:
            sp.add_argument("--by", help="who is writing (or DIGA_BY)")
        sp.set_defaults(fn=fn)

    A = lambda *flags, **kw: (flags, kw)
    SRC, REF = A("source"), A("ref")
    BOX = A("--box", nargs="+", action=OneBox, metavar="X0 Y0 X1 Y1",
            help="one region, in permille of the page (x0 y0 x1 y1), or region:N[+PAD] (dig-a layout); one box a call")
    READER = A("--reader", help="diga-suite:4bit (default when installed), diga-vlm:4bit, vlm[:PROVIDER[:MODEL]], ocr, textlayer (dig-a readers)")
    HINT = A("--hint", help="something the reader should know about this page")
    WHY = A("--why", metavar="CODE[,CODE]", help="R45: why (what is wrong on the print), from `dig-a reasons`; 'other' when none fits, with the text saying it")
    EVID = A("--evidence", metavar="CODE[,CODE]", help="R45: what the value rests on, from `dig-a reasons`; 'no-support' when nothing does")

    cmd("add", purpose.BOOK, cmd_add, "register a PDF", A("file"), A("--slug"), A("--from", dest="source", required=True, help="where the file came from"),
        A("--link", action="store_true", help="link to the file instead of copying it into the library"), by=True)
    cmd("sources", purpose.BOOK, cmd_sources, "list sources")
    cmd("stream", purpose.READ, cmd_stream, "read what the book's reading plan (method/read.toml) asks and is not read yet, with no agent; --dry-run: what is missing, by unit", SRC,
        A("--spec", help="a reading plan other than the book's method/read.toml"), A("--dry-run", action="store_true", help="say what is missing and which units are ready; read nothing"),
        A("--parallel", type=int, default=6, help="pages read at once (the gateway's pool and the GPU's queue share their turns with every run)"),
        A("--pages", nargs="+", action=argforms.Span, help="pdf pages FIRST [LAST] (or FIRST-LAST)"), by=True)
    cmd("book-extract", purpose.READ, cmd_book_extract,
        "idempotent zero-cloud whole-book local extraction and quality triage (layout scan, DigaSuite tables, local blocks, pin, structure proposals, checks, and cross-page schema report)",
        A("slug", metavar="SLUG", help="book slug"),
        A("--pages", metavar="SPEC", help="pdf pages or ranges (e.g. 1-20,25)"),
        A("--canary", type=int, metavar="N", help="deterministic stratified sample of N pages across the book"),
        A("--workers", type=int, metavar="N", help="concurrent local extraction workers (default: 4 on CUDA, 1 on CPU)"),
        A("--force", action="store_true", help="re-extract pages that already have non-retired elements"),
        A("--skip-blocks", action="store_true", help="skip local blocks reading on non-table pages"),
        A("--skip-structure", action="store_true", help="skip structure proposal generation"),
        A("--no-layout", action="store_true", help="skip DigaLayoutNet scan and treat every page as a single-table candidate"),
        A("--report-only", action="store_true", help="recompute global triage report and cross-page anomalies from existing elements without re-reading"),
        A("--dry-run", action="store_true", help="plan page selection and layout without extracting or writing files"),
        A("--json", action="store_true", help="print machine-readable JSON output"),
        by=True)
    cmd("series", purpose.BOOK, cmd_series, "which books of the library belong together (editions, volumes of one series); with SLUG, that book's", A("source", nargs="?"))
    cmd("library", purpose.PEOPLE, cmd_library, "the library's shared copy (Nextcloud): push or pull books as archives, list them (docs/library.md)",
        A("action", choices=["push", "pull", "list", "at"]), A("books", nargs="*", help="book slugs (pull with none: every shared book)"),
        A("--at", help="the shared place: a folder (a synced Nextcloud folder) or an rclone REMOTE:path (or DIGA_LIBRARY_AT)"),
        A("--shared", action="store_true", help="also the library's own files: readers.toml, progress, project log, answers"),
        A("--force", action="store_true", help="push over someone else's newer push, or pull over unpushed work here (kept in .replaced/)"),
        by=True)
    cmd("readers", purpose.READ, cmd_readers, "the ways of reading a page that are set up here")
    cmd("glyphs", purpose.READ, cmd_glyphs, "the reader taught by the book's own digits: whether the book has it, what it reads otherwise than the tables",
        A("where", nargs="+", metavar="BOOK | BOOK/pN[/PART] | CELL", help="a book (its reader in words), a page or part (its sweep), or "
          "cells (digit by digit; REF/rNNN/col, then rNNN/col of the same element: each in turn)"),
        A("--teach", action="store_true", help="teach it from the book's sums that close exactly, then read the whole book with it (minutes; changes no table)"),
        A("--if-due", action="store_true", help="with --teach: only when it never was taught or the book has grown since (what dig-a runs before a run starts)"),
        A("--no-read", action="store_true", help="with --teach: do not read the whole book afterwards (tables are then read when first asked)"),
        A("--sweep", action="store_true", help="list the figures it reads otherwise than the tables hold, the most sure first"),
        A("--pages", nargs="+", help="with --sweep: 30-33, 42 …"), A("--leans", action="store_true", help="also the figures it leans to, not sure"),
        A("--kind", help="only these kinds: mends,pair,key,agreed,sum,differ,alone,held"), A("--max", type=int, default=40, help="lines a kind (0: all)"),
        A("--workers", type=int, help="processes that cut pages side by side (default: half the cores, at most 8)"),
        A("--json", action="store_true"))
    cmd("status", purpose.BOOK, cmd_status, "what is known and read of a source", SRC)
    cmd("fact", purpose.BOOK, cmd_fact, "record a bibliographic fact with its basis; the field 'keys' says how the book prints its footnote keys "
        "('raised bare', 'on the line )', …)", SRC, A("field"), A("value"), A("--basis", required=True), by=True)
    cmd("numbers", purpose.BOOK, cmd_numbers, "how the book prints its figures: thousands and decimal marks, a sign splitting a figure in parts", SRC,
        A("values", nargs="*", help="printed strings to read with the book's format"), A("--page", type=int, help="count a pdf page's cells read"),
        A("--set", metavar="JSON", help='declare it: {"decimal": ",", "thousands": ["."], "parts": [{"mark": "$", "radix": 1000}], "none": ["—"], "by_rate": "truncated", "parens": "value"}'),
        A("--basis", help="with --set: what on which pages shows it"), A("--max", type=int, default=20),
        A("--rates", metavar="CELL=BASE*RATE", help="measure how the book cuts a figure computed by a printed rate (truncated or rounded) on "
          "its clear cells, before declaring \"by_rate\": column ids of its tables, RATE a column printing the rate on its lines or a rate (20%%)"),
        by=True)
    cmd("anchor", purpose.MAP, cmd_anchor, "record that a pdf page carries a printed page number", SRC, A("--pdf-page", type=int, required=True),
        A("--printed", required=True), A("--seen", required=True), by=True)
    cmd("map", common(purpose.MAP), cmd_map, "what the book holds and where", SRC, A("--grep"),
        A("--for", dest="for_", metavar="REF", help="R110: the map entries a doubt's row label or table name point at, on other pages, "
          "with what is read there: where print that would settle it may be"))
    cmd("waits", purpose.DOUBT, cmd_waits, "open doubts that wait on print elsewhere in the book, and which come back now that it is read", SRC,
        A("--unit"), A("--said", action="store_true", help="doubts whose words say another place would settle them, with no place recorded"),
        A("--backfill", action="store_true", help="record the place where the words name exactly one unread pdf page (with --write)"),
        A("--write", action="store_true"), A("--json", action="store_true"), by=True)
    cmd("map-add", common(purpose.MAP), cmd_map_add, "add to the map (an item: an entry, article, table, section, or page furniture)", SRC,
        A("--kind", default="table"), A("--label"), A("--title", required=True),
        A("--printed"), A("--pdf-pages", nargs="*", action=argforms.Pages, metavar="PDF"), A("--basis", required=True),
        A("--parent", metavar="mNNN", help="the item this one sits in (an entry in its section)"), by=True)
    cmd("map-set", purpose.MAP, cmd_map_set, "change an item of the map: its parent (--parent mNNN), more pdf pages (--add-pages), its title, "
        "its pdf pages as a whole (--pages), its kind (--kind)",
        SRC, A("item", metavar="mNNN"), A("--parent", metavar="mNNN"), A("--no-parent", action="store_true"),
        A("--add-pages", nargs="+", action=argforms.Pages, metavar="PDF", help="pdf pages: 90 91, 90,91 or 98-101"), A("--title"),
        A("--pages", "--pdf-pages", dest="pdf_pages", nargs="+", action=argforms.Pages, metavar="PDF", help="the item's pdf pages, all of them: a "
          "page left out is taken from the item (refused while an element or rows on it are part of the item, named; and for a page "
          "outside the book)"),
        A("--kind", help="the item's kind (a bookmark mapped as a section that is a table: --kind table)"),
        A("--same-as", metavar="mMMM", help="drop this item as the duplicate of mMMM (needs --reason): the map and every command "
          "skip it from then on, and what was part of it or sat in it is shown in mMMM; its history stays"),
        A("--reason", help="with --same-as: why it is the same item"),
        A("--drop", metavar="WHY", help="drop this item, saying why (refused while items sit in it or elements are part of it: "
          "then --same-as)"), by=True)
    cmd("part", common(purpose.MAP), cmd_part, "which item (map entry) an element is part of, and its role in it; without --of, show it",
        REF, A("--of", metavar="mNNN", help="the item"), A("--as", dest="role", help="its role: text, forms, sources, caption, head…"),
        A("--continues-from", type=int, metavar="PDF", help="the item began on that pdf page"),
        A("--continues-on", type=int, metavar="PDF", help="the item goes on at that pdf page"),
        A("--none", action="store_true", help="part of no item (with --rows: those rows back in the element's own item)"),
        A("--rows", metavar="rA..rB[,rC]", type=argforms.rows, help="rows of the element, not the whole element, are the part (a block of a table: "
          "one good, one country); ranges in row order; a row is in one such item at most"),
        A("--rows-from-roles", metavar="ROLE", help="one item per block of rows, each beginning at a row with this role and running to "
          "the next; titled by that row's words; needs --kind, sits in --parent (default: the element's item)"),
        A("--kind", help="with --rows-from-roles: the kind of each new item"),
        A("--parent", metavar="mNNN", help="with --rows-from-roles: the item the new items sit in"),
        A("--title-col", metavar="COL", help="with --rows-from-roles: the column whose text titles each item (default: the row's words)"),
        A("--basis", help="with --rows-from-roles: the basis recorded on each new item"),
        A("--dry-run", action="store_true", help="with --rows-from-roles: list what it would make, record nothing"), by=True)
    cmd("ocr", purpose.SEE, cmd_ocr, "word boxes of pages (paddle tiled on the GPU, rapid on the CPU), stored for dig-a pin; --rough: line OCR of a scan for searching", SRC,
        A("pages", nargs="+", help="750, 748-750, 1,5,9 (or the older: first last)"), A("--engine", help="paddle, rapid or paddle,rapid (default: the book's word_ocr, else both)"),
        A("--force", action="store_true", help="run again over pages already stored"), A("--rough", action="store_true", help="the older line OCR of a scan for dig-a find, not word boxes"), A("--dpi", type=int), A("--workers", type=int, default=4))
    cmd("layout", purpose.SEE, cmd_layout, "region boxes of pages from a layout model (advice: nothing applies them); read from one with --box region:N", SRC,
        A("pages", nargs="+"), A("--model", default=None, help="diga-layout (default when weights are installed), v3 (PP-DocLayoutV3), v2, plus-l, l"), A("--force", action="store_true"))
    cmd("pin", common(purpose.PLACE), cmd_pin, "give each settled cell of a table its box on the page (page or element ref), or one cell a box by hand", REF,
        A("--engine"), A("--ocr", action="store_true", help="run dig-a ocr on the page first"), A("--status", action="store_true", help="show the stored pin, change nothing"), A("--faults", action="store_true", help="list what hand-in would refuse about the boxes of this element or page (missing, far too small or too large, outside the row or column, not looked at); change nothing"),
        A("--list", action="store_true", help="list the figures no word confirms"), BOX, A("--clear", action="store_true", help="take a hand box back"),
        A("--auto", action="store_true", help="with ROW/COL: a hand box placed from the traced cells of its row (height) and column (x-range)"),
        A("--fit", action="store_true", help="with ROW/COL and --box or --auto: the box made tight on the ink inside it (c009); with --from-reading, each box"),
        A("--from-reading", nargs="?", const="base", metavar="READING", help="R56: record the boxes a reading returned for its cells (default: the base) as their boxes"),
        A("--from-file", metavar="FILE", help="the boxes an agent worked out, however it did (JSON: [{\"row\", \"col\", \"box\": [x0,y0,x1,y1] permille | null, \"why\": if no box, \"how\": note}], or {\"ROW/COL\": box}; "
                                                    "an entry not of that form, or of a cell the element lacks, is named and refused, the others recorded); with --fit each box made tight on its ink"),
        A("--reviewed", metavar="NOTE", help="say you looked at this element's boxes on the page (dig-a view REF --cells) and what you found: placement is part of a unit's outcome"),
        A("--sheet", action="store_true", help="close crops of the boxes the box rules flag (twelve a sheet), each with its box drawn and why it is flagged"),
        A("--right", metavar="SEEN", help="with ROW/COL: its box is right as it is, seen on a crop sheet made since the box last changed (--sheet); say what the crop shows"), by=True)
    cmd("box-trial", purpose.TOOL, cmd_box_trial, "the box-rules trial's fault count: known faults put back into accepted units' boxes in memory, "
        "shown as each arm checks them (crops of what the rules flag, or the whole table), and scored from a reviewer's verdicts",
        A("source", nargs="?", help="BOOK"), A("units", nargs="*", help="accepted units of the trial"), A("--out", help="where the pictures and key.json go"),
        A("--faults", type=int, default=3, help="faults put back a table"), A("--sample", type=int, default=0, help="real boxes shown blind a table"),
        A("--seed", type=int, default=1), A("--score", nargs=2, metavar=("KEY", "VERDICTS"), help="score a reviewer's verdicts against key.json"))
    cmd("pin-fit", purpose.PLACE, cmd_pin_fit, "box the figures with no box of their own (no word, only OCR noise) on their ink, over the stored pins, no re-pin",
        A("source", nargs="?", help="BOOK, or BOOK/pN[/ELEMENT]"), A("--write", action="store_true", help="store it in the sidecars"),
        A("--paddle", action="store_true", help="read the close-ups with Paddle too (GPU, one start a page); default RapidOCR alone"),
        A("--list", action="store_true", help="each table with figures to box"))
    cmd("pin-widen", purpose.PLACE, cmd_pin_widen, "figures in digit groups ('1 130') boxed over all their groups, or said short, over the stored pins, no re-pin",
        A("source", nargs="?", help="BOOK, or BOOK/pN[/ELEMENT]"), A("--write", action="store_true", help="store it in the sidecars (code 6)"),
        A("--list", action="store_true", help="each table that changes"))
    cmd("pin-order", purpose.RETIRED, cmd_pin_order, "retired: the order rules are a per-book option (source.json pin_order); see docs/pin-fit.md",
        A("source", nargs="?", help="BOOK, or BOOK/pN[/ELEMENT]"), A("--write", action="store_true", help="store it in the sidecars (code 5)"),
        A("--list", action="store_true", help="each table that changes"))
    cmd("pin-noise", purpose.PLACE, cmd_pin_noise, "an OCR word that cannot be the printed figure becomes ocr_noise, not a disagreement: per book, over the stored pins",
        A("source", nargs="?"), A("--write", action="store_true", help="store the result in the sidecars"))
    cmd("explain-sums", purpose.DOUBT, cmd_explain_sums, "try to explain each open sum doubt (look-alike digit, dropped digit, line twice or missing, carried gap) and say what was tried",
        A("source", nargs="?"), A("--write", action="store_true", help="record each attempt on its doubt"),
        A("--list", action="store_true", help="each doubt and what was found"), by=True)
    cmd("repin", purpose.PLACE, cmd_repin, "pages of done units with no layout, word boxes or pin, and pins made by older code: list them, or --run to bring them up to date",
        A("source", nargs="?"), A("--run", action="store_true"), A("--limit", type=int), A("--batch", type=int, default=12, help="pages per layout and OCR batch"), by=True)
    cmd("skim", purpose.SEE, cmd_skim, "glance at pages: kind, printed page number, heading", SRC, A("first", type=int), A("last", type=int, nargs="?"),
        A("--step", type=int, default=1), A("--fresh", action="store_true", help="look again at pages already skimmed"))
    cmd("page", purpose.MAP, cmd_page, "find the pdf page that carries a printed page number", SRC, A("printed"))
    cmd("map-from", purpose.MAP, cmd_map_from, "map the entries of contents (or register) pages that have been read", A("ref", nargs="+", metavar="REF"),
        A("--title", help="column holding the entry (default: the column named 'title', else the first); id, name or position, alternatives with | (label|nr|2), ? = optional"),
        A("--page", help="column holding the printed page (default: the column named 'page', else the last)"),
        A("--label", help="column holding a table number (default: the column named 'label', if any)"), A("--kind", default="section"),
        A("--again", action="store_true", help="map again the lines whose entries were dropped (map-set --drop), as new entries"), by=True)
    cmd("map-check", purpose.MAP, cmd_map_check, "cross-check contents or register pages against the map entries other sources made", A("ref", nargs="+", metavar="REF"),
        A("--title"), A("--page"), A("--label"))
    cmd("map-resolve", purpose.MAP, cmd_map_resolve, "find the pdf pages of mapped entries", SRC, A("--grep"), by=True)
    cmd("notes", purpose.READ, cmd_notes, "what readers have learned about a book (given to later readers)", SRC, A("--add"), by=True)
    cmd("find", common(purpose.SEE), cmd_find, "search a source (regular expression); --series: and the other editions of its series; --library: every book", SRC, A("pattern"), A("--whole", action="store_true", help="first read with the local OCR the pages nobody could search (once; kept), so the whole book is searched (with --series/--library: each book searched)"), A("--workers", type=int), A("--pages", nargs="+", action=argforms.Span, help="pdf pages FIRST [LAST] (or FIRST-LAST) of this book (the other books are searched whole)"), A("--max", type=int, default=40, help="hits shown per book"),
        A("--series", action="store_true", help="R136: also search the other editions and volumes of this book's series in the library (dig-a series SLUG says which, and how dig-a knows); kept, so `refs --none` can record that the series was looked in"),
        A("--library", action="store_true", help="R136: also search every other book of the library"),
        A("--front", type=int, help="with --series/--library: of the other books only their first N pdf pages (with --whole, only those are read), e.g. their explanatory notes"))
    cmd("text", purpose.SEE, cmd_text, "the text of a page, read on first request", REF, READER, BOX, HINT, A("--adopt", metavar="REASON"), by=True)
    cmd("read", common(purpose.READ), cmd_read, "read something on a page as a new element", REF, A("--as", dest="name", required=True), A("--kind", default="table", choices=["table", "text"]),
        A("--reader", default=None, help="default: dig-a's own model (diga-suite:4bit when available, else vlm); or diga-suite, diga-vlm, vlm[:PROVIDER], textlayer, ocr (dig-a readers)"), BOX, HINT, A("--hint-file"),
        A("--number-columns", action="store_true", help="name the columns label, c01, c02 …"),
        A("--labels-from", metavar="REF", help="tell the reader the printed lines of another element, e.g. the settled facing page"), A("--rotate", type=float, default=0, metavar="DEG", help="straighten a skewed scan before the model sees it (as dig-a view --rotate)"),
        A("--no-tables", action="store_true", help="with --blocks: do not read a table the reading sees and no part holds as a table of its own (one more model call each); it stays as rows of the text for you to extract"), A("--blocks", action="store_true", help="R56: read the page as blocks with roles (heading, paragraph, display, example …) and every figure as its own element, with boxes (vision model)"),
        A("--contents", action="store_true", help="R71: read a contents page, list of tables or index line by line: role, level, label, title, page (vision model)"),
        A("--times", type=int, default=1, metavar="N", help="R130: N readings at once, all kept (the first stands as the table until you adopt another); then dig-a readings REF aligns them"), by=True)
    cmd("reread", purpose.READ, cmd_reread, "read an element again and compare", REF, A("--reader", default=None, help="default: dig-a's own model (diga-suite:4bit when available, else vlm); or diga-suite, diga-vlm, vlm[:PROVIDER], textlayer, ocr (dig-a readers)"), HINT, BOX,
        A("--hint-file"), A("--labels-from", metavar="REF"), A("--number-columns", action="store_true"),
        A("--adopt", metavar="REASON", help="make the new reading the base at once"),
        A("--trial", action="store_true", help="a trial reading: keep and compare it, print and count the differences, raise no doubts (use it on settled content)"), A("--rotate", type=float, default=0, metavar="DEG", help="straighten a skewed scan before the model sees it (as dig-a view --rotate)"),
        A("--no-tables", action="store_true", help="with --blocks: do not read a table the reading sees and no part holds as a table of its own (one more model call each); it stays as rows of the text for you to extract"), A("--blocks", action="store_true", help="R56: read again as blocks and figures (REF a page or its text element); --adopt makes the new reading the base"),
        A("--contents", action="store_true", help="R71: read a contents or index element again line by line with roles and levels; --adopt makes it the base"),
        A("--bands", type=int, metavar="N", help="R115: read the region in strips of N printed lines with the same reader and stitch them into one reading (a table whose lines slipped; docs/readers.md)"),
        A("--overlap", type=int, default=2, metavar="K", help="with --bands: lines each strip shares with the next (default 2)"), A("--answers", metavar="iNNN[,iNNN]", help="R115: the diagnoses this replacement answers (check:slip doubts, or yours: dig-a slips --diagnose)"),
        A("--second", metavar="READER", help="R116, with --bands: a second reader of another family (e.g. paddle-vl) reads the same strips; both readings are kept and dig-a agree's report follows"),
        A("--times", type=int, default=1, metavar="N", help="R130: N more readings at once, each kept and compared; then dig-a readings REF"), by=True)
    cmd("agree", purpose.READ, cmd_agree, "two readers of a table: the figures they agree on (alike, the line confirmed on the page, no failing sum) and those to check on a crop",
        REF, A("a", nargs="?", metavar="RID_A", help="the vision model's reading"), A("b", nargs="?", metavar="RID_B", help="the second reader's"),
        A("--all", action="store_true", help="list every figure to look at"), A("--json", action="store_true"))
    cmd("slips", purpose.READ, cmd_slips, "runs of figures a reading put a line or more off their labels, with what shows it; record a diagnosis; move the reader's figures back",
        REF, A("--reading", metavar="RID", help="look in this kept reading instead of the table as it stands (before adopting it)"),
        A("--all", action="store_true", help="also the runs too weakly shown to be raised as doubts"),
        A("--json", action="store_true"),
        A("--diagnose", action="store_true", help="record your diagnosis as a doubt with fields dig-a checks, before acting on it: --kind, "
          "--rows, --cols, --shift, and what showed it (--from-issue, --crop, --sum, --from-reading; one at least)"),
        A("--kind", choices=list(slips.KINDS), default="shift", help="with --diagnose: what is wrong (dig-a diagnose --help); shift: the lines' figures sit --shift lines off "
          "(shift), printed lines the reader made one (merged), figures the reader left out (lost)"),
        A("--rows", metavar="rA..rB", type=argforms.rows, help="with --diagnose: the lines"),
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
    cmd("move", purpose.READ, cmd_move, "move readers' figures to the cells the print puts them in (another column, line or a part of a merged "
        "cell), each move recorded per cell with the diagnosis it answers; checked against your crop, a sum, and the page's words", REF,
        A("--answers", metavar="iNNN", required=True, help="the diagnosis (dig-a diagnose) or check:slip doubt the move answers; the move stays in its lines and columns"),
        A("--rows", metavar="rA..rB", type=argforms.rows, help="the lines whose figures move (default: the diagnosis's)"),
        A("--from-col", metavar="X", help="the column the figures are in now (in --reading RID: that reading's column)"),
        A("--to-col", metavar="Y", help="the column the print has them in (default: the same, with --shift)"),
        A("--shift", type=int, metavar="K", help="the print has them K lines lower (+) or higher (-)"),
        A("--map", metavar="\"rNNN/X>rMMM/Y …\"", help="moves cell by cell; the k-th figure of a merged cell: rNNN/X#2>rNNN/Y"),
        A("--reading", metavar="RID", help="take the figures from this kept reading instead of the table (nothing is left behind): --map names the reading's own ids; --rows names the table's lines, each paired to the reading's line by its figures and label"),
        A("--crop", metavar="\"DPI: rNNN/col=FIG …\"", help="what you saw printed where the move puts figures (a long run: two lines at least half the run apart); a figure with thousands spaces as printed (r012/c03=2 811) or quoted"),
        A("--sum", metavar="RELATION", help="a sum over cells that closes only once the figures move (checked)"), by=True)
    cmd("diagnose", purpose.READ, cmd_diagnose, "record what you judge wrong in a reading as fields dig-a checks, before acting on it: "
        + "; ".join(f"{k}: {v[0]}" for k, v in slips.KINDS.items()), REF,
        A("--kind", choices=list(slips.KINDS), required=True),
        A("--rows", metavar="rA..rB", type=argforms.rows, help="the lines (for missing lines: the lines beside them)"),
        A("--cols", metavar="C[,C]", help="the columns (a lost column: its printed name)"),
        A("--shift", type=int, metavar="K", help="a shift: printed K lines lower (+) or higher (-) than the reading has them"),
        A("--from-issue", metavar="iNNN", help="a doubt with fields that shows it (a check's, a disagreement, one with --relation/--crop/…)"),
        A("--crop", metavar="\"DPI: rNNN/col=FIG …\"", help="what you saw printed in named cells (checked against the table and the kind); a figure printed with thousands spaces as printed (r012/c03=2 811) or quoted (r012/c03='2 811')"),
        A("--sum", metavar="RELATION", help="a sum over cells (as --relation): closes with the figures seen or moved and not as stored; else fails as stored"),
        A("--from-reading", metavar="RID", help="another kept reading that shows it (checked: its lines, columns or cells differ as the kind says)"),
        A("--seen", help="what the print shows, short"), by=True)
    cmd("block", common(purpose.PLACE), cmd_block, "say of a block of a page's text which part it is (--part t05) and which group it stands in (--in \"left column\")", REF,
        A("--part", metavar="PART[/ROWS]", help="the part of this page the block is (t05, head), or the lines of it printed here (footnotes/r001, head/r002-r004); '-' none"),
        A("--in", dest="into", metavar="GROUPS", help="the groups it is inside, outermost first, joined by '>' ('-' none): your words for how the page is built"),
        A("--through", metavar="ROW", help="every block from REF's through this one"), A("--reason"),
        A("--add", action="store_true", help="add a block the reading did not give (REF: the text element; with --after bNNN, else first)"),
        A("--after", metavar="ROW"), A("--as", dest="role", metavar="ROLE", help="with --add: the block's role (footnote, heading, paragraph …)"),
        A("--text", help="with --add: what the page prints there, when no part holds it"),
        A("--box", nargs="+", action=argforms.Box, metavar="X0 Y0 X1 Y1", help="where the block is printed (permille of the page), recorded as "
          "its hand box (as dig-a pin TEXT/bNNN/text --box). A block added in the wrong place is taken out with dig-a drop TEXT/aNNN "
          "--seen … --reason … and added again"), by=True)
    cmd("witness", purpose.DOUBT, cmd_witness, "lay the page's other machine readings (each OCR engine, the PDF's text layer) beside a part or a page: where "
        "they read a figure otherwise. Prints; stores and refuses nothing", REF, A("--all", action="store_true", help="every difference, not the first 40"))
    cmd("blank", purpose.PLACE, cmd_blank, "say that a page prints nothing (checked against its OCR words and the parts on it, or refused); hand-in then "
        "takes it as complete with no element. Without --seen: the statements recorded", REF,
        A("--seen", help="what the page shows: an empty leaf, show-through of the other side, a stain"),
        A("--withdraw", metavar="WHY", help="take the statement back: the page is not blank after all"), by=True)
    cmd("looked", common(purpose.PLACE), cmd_looked, "answer an item of the unit's list that asks a question: you looked and the page is right as it stands "
        "(the item is left off while the fact is the same); without --item: the answers recorded", REF,
        A("--item", metavar="KEY", help="the item's key, as its fix line gives it"), A("--seen", help="what is printed there"),
        A("--because", help="why it stays as it is"), A("--withdraw", action="store_true", help="take the answer back: the item is asked again"),
        A("--held-by", action="append", metavar="PART/ROW[/COL]", help="a printed line no part holds: a unit that holds it, one per flag, repeated; a cell of a table's printed head is PART/header/COLS (checked: together they must spell it, and none holds its own printing elsewhere)"),
        A("--not-print", metavar="WHAT", help="a printed line no part holds that is no print at all (show-through, a stain, an OCR invention)"),
        A("--garbled-of", action="append", metavar="PART/ROW[/COL]", help="a line no part holds that is the OCR's garbled reading of a printed "
          "line these units hold ('Astios poy...' for 'Autres pays'), one per flag; a head cell is PART/header/COLS, placed by its box (dig-a pin PART/header/COLS --box where it is printed) (checked: they stand where the line is)"),
        A("--untold", metavar="WHAT", help="a printed line no part holds that you looked at on the print and cannot settle with the claims above: "
          "what you tried and what you found; a person then sees the line with your finding"), by=True)
    cmd("see", purpose.SEE, cmd_see, "ask the vision model any question about a page or a region (--box); prints the answer, stores nothing", REF,
        A("--ask", required=True, help="the question, in your words"), BOX, READER)
    cmd("contents", purpose.MAP, cmd_contents, "contents pages and indexes: a book's (SLUG), or one element's lines with role and level, the pdf page and "
        "element each page number names, and the link check; REF/ROW --as ROLE [--level LEVEL] records what a line is",
        A("ref", metavar="SLUG[/pN[/EL[/ROW]]]"), A("--as", dest="role", choices=list(contents.ROLES) + ["-"]),
        A("--level", choices=list(contents.LEVELS)), A("--reason"), A("--open", action="store_true", help="only entries with a page number not linked to its element"),
        A("--json", action="store_true"), by=True)
    cmd("figures", purpose.MAP, cmd_figures, "the figures of a book or page (number, caption, box, what it shows, lettering); on one figure set --shows/--number/--caption",
        A("ref", metavar="SLUG[/pN[/figNN]]"), A("--shows"), A("--number"), A("--caption"), by=True)
    cmd("refs", common(purpose.MAP), cmd_refs, "printed references (footnote marks, 'see notes at end of table', '(continued)', 'see Table 12', Eq. (3), "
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
        A("--box", nargs="+", action=argforms.Box, metavar="X0 Y0 X1 Y1", help="with --place: where on that page (permille)"),
        A("--external", metavar="TEXT", help="a work outside the book (recorded, never chased)"),
        A("--none", metavar="WHY", help="no target: not-printed (the book prints no note for it), not-a-mark (an exponent, a unit), not-found"),
        A("--looked", help="with --none: what you looked at"), A("--why", help="one line: why extracted, only linked, or none"),
        A("--withdraw", metavar="xN", help="take back a recorded reference (--why)"), by=True)
    cmd("import", common(purpose.READ), cmd_import, "keep a CSV made elsewhere as a reading", REF, A("csv"), A("--method", required=True, help="how it was made"),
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
    cmd("typed", purpose.READ, cmd_typed, "the typed figures of an element (or a book's) that differ from every vision model reading, and what the "
        "record says of each; --crossread puts the readers on a crop of each first (agree: a note of what they read, no check against the print; else a doubt for your eye)",
        A("ref", metavar="SLUG[/pN[/ELEMENT]]"), A("--crossread", action="store_true", help="read each unanswered one on its crop (R108) and record the result"),
        A("--flag", action="store_true", help="raise a doubt check:typed on each unanswered one at once, without asking the readers first"),
        A("--all", action="store_true", help="list every such cell, answered ones too"), READER, by=True)
    cmd("first-look", purpose.DOUBT, cmd_first_look, "an agent's first look at what the OCR or another reading reads otherwise and at sums nothing "
        "explains: the sums, then both reader families on a close crop; what they settle is recorded, the rest stays a doubt with what was tried",
        A("ref", metavar="SLUG[/pN[/ELEMENT]]"), A("--list", action="store_true", help="list the places that wait for a first look; nothing written"),
        A("--no-readers", action="store_true", help="the sums only, without asking the readers"),
        A("--in-print", metavar="iNNN", help="after looking at the print: a sum gap nothing explains is the print's own (the R83 note, the doubt decided)"),
        A("--seen", help="with --in-print: what the print shows, total and lines"), READER, by=True)
    cmd("compare", purpose.READ, cmd_compare, "compare a kept reading with the current content, raising a doubt where they differ", REF, A("reading"),
        A("--figures", action="store_true", help="compare rows of figures in order, ignoring labels"), by=True)
    cmd("readings", common(purpose.READ), cmd_readings, "every reading of a table aligned to it line by line (structure first: lines only some readings have, merged, split, slid), then per cell what each said, with the page's other readings and the sums",
        REF, A("--against", metavar="RID", help="align to this reading instead of the table (to choose a reading before adopting one)"),
        A("--rows", metavar="rA..rB", type=argforms.rows, help="only the cells of these lines of the table"), A("--all", action="store_true", help="every figure cell, not only those the readings differ on"),
        A("--json", action="store_true"),
        A("--brief", action="store_true", help="c041: one line a cell (readings, witnesses, the book's own digits, sums, what settles it); "
          "cells settled already are counted, listed with --all"),
        A("--settle-strong", action="store_true", help="R131: every cell where a sum closes with exactly one of the values read (\"strong\"), "
          "and no other value read closes it even with other lines as a reading gave them: corrected to that value, or its readers' doubts "
          "closed, each with its relation recorded (as fix --relation). Lists what it would do; --apply does it"),
        A("--apply", action="store_true", help="with --settle-strong: do it"), by=True)
    cmd("reconcile", common(purpose.READ), cmd_reconcile, "the first act on a table's figures: the reconstruction that best explains "
        "every reading (by family) and the page's sums, proposed cell by cell with what supports and what speaks against each, plainly "
        "supported first; you accept, refuse, send to a reader on a crop, or look", REF,
        A("--accept", metavar="plain|ROW/COL[=VALUE],…", help="take proposals as your judgement: 'plain' every plainly supported one, or "
          "the cells named; each recorded as reconciled (who read it, the sums), never as seen, its claim checked now and at hand-in"),
        A("--because", help="with --accept on a contested proposal: why you take it all the same"),
        A("--all", action="store_true", help="also list the cells another family reads otherwise that no sum checks"),
        A("--measure", action="store_true", help="REF a book (SLUG): how often two families of readers shared a misread on its settled "
          "cells, measured over every table (slow; each reconcile listing measures its own table)"),
        A("--apply", action="store_true", help=argparse.SUPPRESS), A("--leave", help=argparse.SUPPRESS), by=True)
    cmd("recompare", purpose.READ, cmd_recompare, "compare all kept readings with the content again (after adopting another base), then vote", REF, by=True)
    cmd("vote", purpose.READ, cmd_vote, "settle disagreements between three or more readings by majority", REF, by=True)
    # the old options are still taken, so that every old call (a brief, a note) gets the retirement message, not a parser error
    cmd("batch", purpose.RETIRED, cmd_batch, "retired: read pages with dig-a read … --times N, then dig-a readings REF", A("args", nargs="*"),
        A("--as", dest="name"), A("--reader"), HINT, A("--hint-file"), A("--readings"), A("--extra"), A("--hint-even"), A("--hint-odd"),
        A("--number-columns", action="store_true"), A("--labels-from-facing", action="store_true"), A("--parallel"), by=True)
    cmd("adopt", purpose.READ, cmd_adopt, "make another reading the base", REF, A("reading"), A("--reason", required=True),
        A("--carry", action="store_true", help="carry earlier corrections onto it (default for machine readings)"),
        A("--fresh", action="store_true", help="do not carry earlier corrections (default for a typed/imported table)"),
        A("--no-tables", action="store_true", help="a blocks reading: do not read the tables it sees and no part holds as tables of their own"), A("--answers", metavar="iNNN[,iNNN]", help="R115: the diagnoses this replacement answers (check:slip doubts, or yours: dig-a slips --diagnose)"), by=True)
    cmd("show", common(purpose.SEE), cmd_show, "an element's content (ref@N for an earlier version)", REF, A("--csv", action="store_true"),
        A("--lines", action="store_true", help="in the import --lines format, to edit and import back (with --reading: that reading's)"),
        A("--no-keys", action="store_true", help="hide the footnote keys the reading set aside"),
        A("--wide", action="store_true", help="do not cut labels and cells at 28 characters"),
        A("--rows", metavar="rA..rB[,rC]", type=argforms.rows, help="only these lines (ranges in the table's order), instead of the whole table"),
        A("--match", metavar="REGEX", help="only the lines a cell of which matches (a country, a figure)"),
        A("--reading", metavar="ID", help="one kept reading as it was read (a blocks reading: each block's role and the part it is), "
                                          "to compare readings before adopting one"))
    cmd("view", common(purpose.SEE), cmd_view, "an image of a page, element, row or cell; of several cells, one contact sheet",
        A("ref", nargs="*", help="a page, element, row or cell; several cells (REF/ROW/COL, then rNNN/COL of the same element) give one "
          "contact sheet, each crop labelled with its cell, stored value and OCR word"),
        A("--list", metavar="FILE", help="the cells of a contact sheet, one a line"),
        A("--cols", type=int, help="contact sheet: crops a row (by default as many as keep the sheet whole on screen)"), BOX,
        A("--dpi", type=int, help="in a run, a picture is shown to you at most [view] shown_px on its long side (harness-run.toml): "
          "a larger one is rendered at the dpi that fits, and the view says so"), A("--pad", type=float, default=0),
        A("--out", metavar="PATH", help="write the picture to PATH too (a .png in your run folder; an old file there is removed first, "
          "so a view that fails leaves none; outside a run, a new file outside the library's sources): send this command and a Read of PATH in the same message, the Bash call first, and "
          "the picture comes in one request, not two"),
        A("--rotate", type=float, default=0, metavar="DEG", help="rotate the image to straighten a skewed scan (e.g. -1.2)"),
        A("--grid", action="store_true", help="draw permille marks (red: down, blue: across) to place boxes"),
        A("--layout", action="store_true", help="draw the page's stored layout regions (dig-a layout), numbered"),
        A("--cells", action="store_true", help="draw an element's pinned cell boxes by status, and the printed lines no cell holds (dig-a pin)"),
        A("--ys", action="store_true", help="print as text where each printed line (or each row of an element) is, in permille, to pick a box without the image"),
        A("--plain", action="store_true", help="a cell's crop without the frame round the cell's own box"))
    cmd("crossread", common(purpose.DOUBT), cmd_crossread, "ask the readers about cells, as text: each cell described by the vision model and read by "
        "the local OCR, compared with the stored value and the table's sums; says which cells still need your look",
        A("ref", nargs="*", help="cells (REF/ROW/COL, then rNNN/COL of the same element), a row (REF/ROW: its figures), or an element with --open"),
        A("--list", metavar="FILE", help="cells, one a line"),
        A("--open", action="store_true", help="an element's held cells (?) and the cells of its open doubts"), BOX,
        A("--reader", default=None, help="vision reader: default uses local DigaVLM when available (else vlm); or vlm[:PROVIDER[:MODEL]]"),
        A("--no-ocr", action="store_true", help="leave out the local OCR"), A("--no-vlm", action="store_true", help="leave out the vision model"),
        A("--parallel", type=int, default=8, help="vision-model calls at a time (the provider's own limit still holds)"),
        A("--max", type=int, default=80, help="refuse more cells than this"), A("--json", action="store_true"))
    cmd("sheet", purpose.SEE, cmd_sheet, "many pages at a glance, as one image", SRC, A("first", type=int), A("last", type=int), A("--step", type=int, default=1),
        A("--cols", type=int, default=6), A("--dpi", type=int, default=40))
    cmd("quality", purpose.TOOL, cmd_quality, "how much of each element's first reading had to be repaired", SRC, A("--element", help="only elements with this name"),
        A("--first-by", metavar="TEXT", help="only elements whose first reading was made by someone whose name contains TEXT"))
    cmd("diff", purpose.TOOL, cmd_diff, "compare an element with the same element in another library (a trial copy)", REF, A("--other", required=True, metavar="LIBRARY"),
        A("--max", type=int, default=20))
    cmd("coverage", common(purpose.PLACE), cmd_coverage, "the printed lines no part holds where they are printed", REF, A("--figures", action="store_true", help="also the figure words (dig-a ocr) that no settled cell claims"),
        A("--without", action="append", metavar="PART", help="as if these parts (names, comma-separated) were not there: what retiring them would leave unheld"),
        A("--json", action="store_true", help="every printed line with what holds it"),
        A("--text-only", action="store_true", help="also list the lines held only by the text of a unit whose place is unknown"))
    cmd("trace", purpose.SEE, cmd_trace, "where a value came from and what happened to it", REF, A("--json", action="store_true"))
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
            A("--candidates", metavar="A|B", help="R114: the readings the print leaves (look-alike digits): \"139.381|130.381\"; of the cell's footnote key: \"^4^|^5^\""),
            A("--fact-file", metavar="FILE", help="R114: the same fields as JSON: {\"relation\": [...], \"same\": [...], \"crop\": [{\"dpi\": 700, "
                "\"saw\": \"...\"}], \"read\": {\"vlm\": \"...\"}, \"candidates\": [...], \"text\": \"...\"}")]
    cmd("flag", purpose.DOUBT, cmd_flag, "raise a doubt about a cell, row or element", REF, A("--reason", required=True, help=f"at most {facts.MAX_TEXT} characters; the rest in the fields"),
        A("--found-by", default="reader"), WHY, EVID, CITES, WAITS, *FACT, by=True)
    cmd("misfit", purpose.HAND_IN, cmd_misfit, "a book's own check does not fit a place the print shows right: REF/ROW[/COL] records the "
        "claim (accepted, check pending, for the book's step); SLUG lists them; --withdraw, --taught or --refused answers one",
        A("ref", metavar="SLUG[/pN/EL/ROW[/COL]]"),
        A("--seen", help="what the print shows at that place"), A("--because", help="why the book's check is wrong about it (the shape it does not know)"),
        A("--crop", action="append", metavar="DPI:WHAT", help="the look it rests on: \"600:a dash beside the brace, for the whole block\""),
        A("--withdraw", metavar="mNNN", help="take a claim back (the check passes there)"),
        A("--taught", metavar="mNNN", help="the book's step: the check now reads the shape"),
        A("--refused", metavar="mNNN", help="the book's step: the check was right there"),
        A("--how", help="with --withdraw, --taught or --refused: what changed, or what the print shows"),
        A("--open", action="store_true", help="with SLUG: only the open claims"), by=True)
    cmd("name", common(purpose.MAP), cmd_name, "an element's name for a reader: REF --printed \"Table 57C · title\" or --ours \"…\"; BOOK --missing, --coverage, --backfill",
        A("ref", nargs="?", help="an element (slug/pN/name), or a book"), A("--printed", help="the table number and title as printed (shorten the title, keep the number); at most "
                                                                                       f"{names.MAX} characters"),
        A("--ours", help=f"a short description in your words, when the print gives no name; at most {names.MAX} characters"), A("--missing", action="store_true"),
        A("--coverage", action="store_true"), A("--backfill", action="store_true"), A("--dry-run", action="store_true"), by=True)
    cmd("reasons", purpose.DOUBT, cmd_reasons, "reason codes: the list; REF --issue iNNN --why/--evidence records a doubt's codes; --other, --coverage, --backfill",
        A("ref", nargs="?", help="a book (for --other/--coverage/--backfill) or an element"), A("--issue"), WHY, EVID, A("--text", help="what 'other' means here"), CITES,
        A("--other", action="store_true", help="doubts coded 'other', grouped: recurring ones become codes in a project step"),
        A("--coverage", action="store_true", help="coded share per book and kind (doubt, held, misprint)"),
        A("--backfill", action="store_true", help="code the doubts written before the codes, by deterministic rules (only where a rule is sure)"),
        A("--dry-run", action="store_true"), by=True)
    cmd("check", common(purpose.DOUBT), cmd_check, "let a table check its own arithmetic",
        A("ref", help="one element, SLUG/pN/ELEMENT (no --page: several pages' open doubts are `dig-a issues SLUG --page N`)"),
        A("--dry-run", action="store_true", help="show what it finds without raising or settling any doubt"), by=True)
    cmd("fix", common(purpose.SETTLE), cmd_fix, "correct a cell after looking at the page", REF, A("--to", required=True), A("--seen", required=True, help="what is literally printed there, as you saw it (dig-a reconcile REF first: what the readings and a sum settle "
          "is proposed there, and accepted as reconciled with no look). Where the readers of the cell disagree, a digit none of them reads is "
          "taken only named on a crop that can show it (--crop \"600:[k]=d what it shows\", at 600 dpi or the scan's own if more); else hold it"),
        A("--reason", required=True, help=f"at most {facts.MAX_TEXT} characters; the rest in the fields"), A("--expect", help="refuse unless the cell currently holds this"), BOX, *FACT,
        A("--with", dest="with_", action="append", metavar="rNNN/COL=VALUE", help="another cell of this table corrected in the same look "
          "(repeat it): the --relation is checked with every changed cell in place, and each is recorded with it (two coupled slips "
          "and the total they break, in one call); each with its own --seen-with"),
        A("--seen-with", dest="seen_with", action="append", metavar="rNNN/COL=SEEN", help="what is printed at a --with cell (one for each: --seen is the named cell's only)"), by=True)
    cmd("hold", common(purpose.SETTLE), cmd_hold, "hold an illegible figure in one call: fix to the form with ?, keep a doubt open, say what to use meanwhile", REF,
        A("--to", help='the held form: the figure as printed with one ? for each character the print does not show, e.g. "7?6", "1.??9$200" '
          '(a claim that settles it checks the visible characters against its value); omit it (or give the form the cell has) when the cell already holds a "?"'), A("--seen", required=True), A("--use", required=True, help="the value to use meanwhile"),
        A("--decision", help=f"a few words (at most {facts.MAX_TEXT} characters) for what the fields do not hold"), A("--reason"), A("--expect"), BOX,
        (WHY[0], {**WHY[1], "required": True}), (EVID[0], {**EVID[1], "required": True}), CITES, WAITS, *FACT, by=True)
    cmd("amend", purpose.SETTLE, cmd_amend, "correct many cells from an edited CSV of the content, after one look at the page", REF, A("csv"),
        A("--seen", required=True), A("--reason", required=True), BOX, A("--answers", metavar="iNNN[,iNNN]", help="R115: the diagnoses this replacement answers (check:slip doubts, or yours: dig-a slips --diagnose)"), by=True)
    cmd("confirm", common(purpose.SETTLE), cmd_confirm, "settle a doubt: the value stands (on a cell with no doubt, --outcome 'as printed' --no-doubt records that it was "
        "checked against the print)", REF, A("--seen", required=True), A("--note", help=f"at most {facts.MAX_TEXT} characters; the rest in the fields"), A("--issue", help="one issue by id"), A("--no-doubt", action="store_true", help="the cell has no doubt: record that it was checked against the print and stands"), A("--rows", metavar="rA..rB", type=argforms.rows, help="all doubts on these rows"),
        A("--outcome", default="as printed", choices=["as printed", "not an error", "misprint kept", "other"],
          help="none fits: other, with --propose \"name: what it means\" (R120: never the nearest one that is not true)"),
        A("--propose", metavar="NAME: MEANING", help="with --outcome other: the outcome the list lacks, collected for a person (dig-a proposals)"),
        WHY, EVID, CITES, *FACT,
        A("--resettle", action="store_true", help="R52: settle a closed doubt (--issue) again with a new outcome; --note says why the understanding changed"), by=True)
    cmd("proposals", purpose.TOOL, cmd_proposals, "the kinds agents proposed where a closed list (outcomes, diagnosis kinds, …) had none that fit",
        A("source", nargs="?"), A("--json", action="store_true"))
    cmd("decide", common(purpose.SETTLE), cmd_decide, "record what to use meanwhile for an open doubt, and why (the doubt stays open; a person is asked unless a --settled-by claim holds)", REF,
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
               "Or read: (R132: a digit that cannot be told on a crop, --crop \"DPI:[k]=? …\", where the readings have one on record: "
               "two families of readers agree; --use that figure; the cell keeps its ?; never under a stated limit of the source). "
               "Or untold: (R132, R138: nobody can tell the digit and nothing gives it: a look at 600 dpi or more, --crop \"DPI:[k]=? "
               "what is there\", the book's own digits cannot tell it either, no digit on record, no sum gives one; --use the cell as it "
               "stands, ? kept; refused where a reader reads the digit, a digit is on record (read:) or a sum gives one). "
               "Checked, the doubt is not a question for a person; refused when it does not hold. A cell with no open doubt of its own "
               "gets one, raised by this decision (no dig-a flag first; --why and --evidence required)"),
        A("--with", action="append", metavar="CELL=VALUE", dest="with_",
          help="another held cell of the sum: claim restored together with this one, and its value to use (rNNN/col=VALUE or "
               "pN/part/rNNN/col=VALUE; repeat for each). Every reading of the hidden digits of these cells is tried: accepted only when "
               "exactly one closes the sum and it is the values given; each cell's open doubt is decided with the same claim"), by=True)
    cmd("complaints", common(purpose.HAND_IN), cmd_complaints, "agents' harness complaints, filed and counted until fixed or rejected", SRC,
        A("--unfiled", action="store_true", help="harness lines of reports not yet filed"),
        A("--file", metavar="UNIT", help="file a report's complaint: with --text (new), --same cNNN (seen again) or --nothing \"why\" (its harness line needs none)"),
        A("--nothing", metavar="WHY", help="with --file: why the report's harness line needs no complaint"),
        A("--text"), A("--same", metavar="cNNN"), A("--scope-new", choices=["book", "dig-a", "diga"], dest="scope_new"),
        A("--recurs", metavar="SLUG:cNNN,…", help="with --text: the complaints (any book) marked fixed whose cause this is again; without it, found by their words"),
        A("--fixed", metavar="cNNN"), A("--rejected", metavar="cNNN"), A("--reopen", metavar="cNNN"), A("--how"),
        A("--awaiting-refresh", metavar="cNNN", help="fix ready, awaiting refresh: the cause is fixed in dig-a, the legacy pages still need "
          "`harness refresh`; stays open, closed when every unit on its comment's pages is refreshed"),
        A("--scope", nargs=2, metavar=("cNNN", "book|diga")), A("--all", action="store_true"),
        A("--claim", metavar="cNNN", help="R57: a complaint that says dig-a lacks or cannot do something, checked: with --verified or --refuted"),
        A("--verified", metavar="HOW", help="--claim: it holds; how it was checked (code, docs, a command tried)"),
        A("--refuted", metavar="WHY", help="--claim: it does not hold, and why"), A("--in-part", action="store_true", help="--refuted: only in part"), by=True)
    cmd("benchmark", purpose.TOOL, cmd_benchmark, "re-read a book's benchmark tables with its current method and score them", SRC,
        A("--history", action="store_true", help="only print earlier scores"), by=True)
    cmd("progress", purpose.TOOL, cmd_progress, "is dig-a improving: per book and day (or wave) units, minutes and $ per unit, first-reading error, errors caught, doubts, coverage, benchmark, steps",
        A("source", nargs="?"), A("--since", metavar="YYYY-MM-DD"), A("--by", choices=["day", "wave"], default="day"),
        A("--steps", action="store_true", help="list each step under its bin with what it claimed"), A("--json", action="store_true"))
    cmd("reading-trial", purpose.TOOL, cmd_reading_trial, "try one reading change on the benchmark tables against the current method, kept only if better beyond the noise", SRC,
        A("--change", help="what is tried, in a few words"), A("--hint", metavar="FILE", help="this hint file instead of each table's own"),
        A("--prompt-note", help="a line added to each table's hint"), A("--box", metavar="pad:N|page", help="each table's box widened by N permille (negative narrows), or the whole page"),
        A("--reader", help="another reader for the trial reads (default: dig-a's default reader, e.g. diga-suite:4bit, diga-vlm:4bit, vlm)"),
        A("--model", help="another vision model for the trial reads"), A("--repeat", type=int, help="reads per arm (default: [benchmark] repeat, 2)"),
        A("--markup", action="store_true", help="R53: the trial reads ask for the printed formatting as markup (docs/markup.md); values are scored on the plain text"),
        A("--tables", nargs="+", metavar="pNNN/NAME", help="only these benchmark tables"), A("--ideas", action="store_true", help="list ideas for a change"),
        A("--fresh-baseline", action="store_true", help="re-read baseline tables even when an unchanged baseline score is already in benchmark.jsonl"), by=True)
    cmd("lessons", purpose.TOOL, cmd_lessons, "what every book learned (brief lessons, experiment results), searchable",
        A("pattern", nargs="?"), A("--book"), A("--limit", type=int, default=25))
    cmd("blobs", purpose.PEOPLE, cmd_blobs, "the sources' original files kept in the store (self-contained): status here, push to a store, pull back by hash",
        A("action", choices=["status", "push", "pull"]), A("store", nargs="?", help="an rclone remote (nc-csic:agents/dig-a-online, r2:BUCKET) or a folder"))
    cmd("pictures", purpose.MAP, cmd_pictures, "the book's pictures (drawn forms, seals, symbols in text or cells), each with an id: list, --check, --register-cells",
        SRC, A("--page", nargs="+", help="pdf pages"), A("--check", action="store_true", help="a ▣ with no id, an id whose place is lost or used twice"),
        A("--hashes", action="store_true", help="with --check: also re-cut each crop and compare its hash"),
        A("--register-cells", action="store_true", help="give ids to cells that are only ▣ and have a box (a forms table's drawn forms)"), by=True)
    cmd("over", purpose.TOOL, cmd_over, "measure over the whole library in parallel: SCRIPT defines each(el, st) -> anything JSON holds, or None; results to "
        "SCRIPT.results.jsonl, numbers summed per book (reads only)", A("script"), A("--books", help="only these books, comma separated"),
        A("--kind", default="table", choices=["table", "text", "all"]), A("--workers", type=int), A("--out", metavar="FILE"))
    cmd("judge", purpose.TOOL, cmd_judge, "an independent agent (Opus) judges a proposed change: useful overall, a book's matter, a page's matter, or ad hoc",
        A("paths", nargs="*", help="what changed (git diff HEAD of these paths, new files included); default everything"),
        A("--why", help="why the proposer says it is needed"), A("--book", help="the change is for this book (its method, hints, brief, checks)"),
        A("--change", metavar="FILE", help="a description of the change instead of a diff"),
        A("--dry-run", action="store_true", help="print the command and the prompt, launch nothing"))
    cmd("project", purpose.TOOL, cmd_project, "the project harness: feedback from every book improves dig-a itself. run: the project step, on a copy of "
        "dig-a's code of its own (books wait only until it is under way); its change is judged and, kept, brought into this checkout "
        "for the coordinator to commit. status: whether one is due, under way or ended with nothing kept, and what to do next",
        A("action", choices=["status", "feedback", "improve", "run", "land", "recheck"]),
        A("run_id", nargs="?", metavar="RUN", help="land: the project run whose change a judge kept and that could not be brought in when it "
          "ended (dig-a project status names it)"),
        A("--what"), A("--result"), A("--unchanged-because"),
        A("--task", metavar="FILE", help="run: a change to dig-a (a tool run, on Opus, in the repository itself) instead of the project step"),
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
    sp.purpose = purpose.TOOL
    sp.add_argument("rest", nargs=argparse.REMAINDER)
    sp.set_defaults(fn=lambda a: __import__("diga.cost", fromlist=["main"]).main(a.rest))
    cmd("harness", common(purpose.HAND_IN), cmd_harness, "run a book harness: hand out units, accept them on checks, force an improvement step between waves", A("action", choices=["init", "status", "next", "brief", "done", "release", "improve", "recheck", "refresh-list", "refresh", "run", "runs"]),
        SRC, A("unit", nargs="?"),
        A("--wave", action="store_true", help="run: the next units of the wave, one agent each, in parallel"),
        A("--n", type=int, help="run --wave: this many units (default: [book] wave less the units done since the last step)"),
        A("--step", action="store_true", help="run: the book's improvement step"),
        A("--until-settled", action="store_true", help="run: units (--units N, default none), then rounds of a triage, which settles what its evidence settles (R132), and the runs it asks for, until nothing is left that an agent could settle (R89); with --dry-run: what is left, the triage's prompt and what its token lets it change"),
        A("--triage-only", action="store_true", help="run: the triage alone (R132): it settles what its evidence settles on the accepted units' pages and places the rest; no catch-up and no other run is started; the report says what it settled, changed and left"),
        A("--units", type=int, help="run --until-settled: run this many more units first"), A("--rounds", type=int, default=3, help="run --until-settled: at most this many rounds (default 3)"),
        A("--no-catch-up", action="store_true", help="run --until-settled: do not first refresh the accepted units that are behind dig-a as it is now"),
        A("--note", metavar="FILE", help="run: the coordinator's context for the agent (purpose, what exists), added to its prompt"),
        A("--dry-run", action="store_true", help="run: print the command and the prompt, launch nothing, claim nothing; done: list what hand-in would refuse now, record nothing (the book's own [done] check commands still run)"),
        A("--take-over", action="store_true", help="run: start a run on a unit claimed by a session that holds no run"),
        A("--refresh", action="store_true", help="R51: brief/done/release of a refresh of an accepted unit (harness refresh claims one)"),
        A("--json", action="store_true", help="refresh-list: the checklists as JSON; runs --time: the measures as JSON"),
        A("--time", nargs="*", metavar="RUN", help="runs: where each unit run's minutes and dollars went, what the agent was doing, and the same for the set: "
          "the runs named (a run id, a wave, or the start of run ids such as 20261129T12), or the last wave"),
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
        A("--comments", action="store_true", help="run: one agent on every reviewer comment queued for the book (R63; `dig-a comments --work` starts these)"), A("--pages", help="run --trial: one to four pdf pages, e.g. 1106-1107; recheck: only the accepted units on these pages"),
        A("--full", action="store_true", help="recheck: run every unit, also those unchanged since they passed"),
        A("--after", metavar="WHAT", help="recheck --pages: what changed those pages outside a unit run (a person's answers, a review run); "
          "a unit whose hand-in fails now is listed as owing a refresh"), by=True)
    cmd("left-out", purpose.PLACE, cmd_left_out, "record that lines on some pages are left out of every element on purpose (method/left-out.toml, locked like record)", SRC,
        A("pages", help="pdf pages: 362, 362,363 or 350-353"), A("--why", required=True, help="what the lines are and where they are held, or why they are not content"), by=True)
    cmd("record", purpose.HAND_IN, cmd_record, "append TOML to a book's method file safely (locked, validated)", SRC, A("file", help="e.g. method/experiments.toml"),
        A("--text"), A("--text-file"))
    cmd("review", purpose.PEOPLE, cmd_review, "a local page showing open doubts with their crops, for a person to settle", A("source", nargs="?"),
        A("--port", type=int, default=8765), A("--out", help="write a static snapshot instead of serving"),
        A("--all", action="store_true", help="also doubts with no working decision yet (still being worked)"), by=True)
    cmd("relay", purpose.TOOL, cmd_relay, "the one way to the CSIC gateway: a local service that holds its key and its limits (requests and "
        "tokens a minute, requests in flight) for every caller; serve: run it; status: is it up, who used what; key: store the key it reads",
        A("action", choices=["serve", "status", "key", "install"], nargs="?", default="status",
          help="install: write the systemd --user unit, enable and start it (again: the same; kept running, Restart=always)"),
        A("--minutes", nargs="+", default=["10", "60"], metavar="N", help="status: the spans of time summed up, in minutes"),
        A("--stdin", action="store_true", help="key: read the key from standard input, not from the environment"))
    cmd("models", purpose.TOOL, cmd_models, "dig-a's own local neural models (DigaSuite, DigaVLM, DigaCellNet, DigaRestoreNet, DigaLayoutNet): status, download weights from Hugging Face Hub, zero-shot cell check, or dataset harvest",
        A("action", choices=["status", "download", "check", "harvest"], nargs="?", default="status"),
        A("target", nargs="?", metavar="REF", help="check: element REF (SLUG/pN/ELEMENT)"),
        A("--preset", choices=["cpu", "gpu", "all"], default="cpu", help="download: weight preset to fetch (default: cpu)"),
        A("--repo", help="download: Hugging Face Hub repo ID (default: $DIGA_HF_REPO or lbm364dl/dig-a-models)"),
        A("--dest", metavar="DIR", help="download: target weights directory (default: $DIGA_MODELS_DIR or weights dir)"),
        A("--revision", default="main", help="download: Hugging Face Hub branch or tag (default: main)"),
        A("--component", action="append", metavar="NAME", help="download: filter by component (layout, restore, cell, vlm) or exact path; repeatable"),
        A("--dry-run", action="store_true", help="download: list files and URLs without writing to disk"),
        A("--force", action="store_true", help="download: re-download even when local files match"),
        A("--no-verify", action="store_true", help="download: skip manifest SHA-256 verification"),
        A("--dpi", type=int, default=300, help="check: crop rendering DPI (default 300)"),
        A("--min-conf", type=float, default=0.78, help="check: confidence threshold to flag disagreements (default 0.78)"),
        A("--out", metavar="DIR", help="harvest: output directory for training datasets (default: <repo>/data)"),
        A("--only", choices=["all", "restoration", "benchmark", "cells", "vlm"], default="all", help="harvest: which dataset split to export"),
        A("--workers", type=int, default=8, help="harvest: parallel worker processes"),
        A("--json", action="store_true"))
    cmd("viewer", purpose.PEOPLE, cmd_viewer, "a local web viewer: the scan beside what dig-a extracted from it, for every book; a person records comments, notes on the print and decisions on figures there",
        A("--port", type=int, default=8770), A("--host", default="127.0.0.1", help="address to listen on (default: this computer only)"),
        A("--agents", action="store_true", help="also run the comments worker (as `dig-a comments --work`): comments sent to agents start runs (R63)"))
    cmd("publish", purpose.PEOPLE, cmd_publish, "the viewer online (docs/online.md): a static site with its function in OUT/site, page images and comments for a Nextcloud folder in OUT/cloud; incremental",
        A("out"), A("--books", nargs="+", metavar="SLUG[:PAGES]", help="books to publish, each optionally with pdf pages (iia-1938-39:302-305,310); default: every book with something read"),
        A("--images", choices=["share", "proxy"], default="share", help="share: images from a public URL (--image-url: an R2 public bucket or a Nextcloud share link); proxy: through the function, behind the login"),
        A("--image-url", help="URL template of an image, with {path} (slug/p0012.jpg), or {dir} and {file}; e.g. https://cloud.example.org/public.php/dav/files/TOKEN/{path}"),
        A("--function", default="/fn", help="where the function answers (default /fn)"),
        A("--project", help="the Cloudflare Pages project's name, written into OUT/site/wrangler.toml"),
        A("--live", action="store_true", help="the whole of a publish in one go (R100): pull what reviewers wrote online into the books, publish, deploy the site, push images and comments to the store (needs --r2-bucket and wrangler logged in)"),
        A("--dry-run", action="store_true", help="--live: say what the store holds and what would be imported and uploaded; change nothing"),
        A("--store-only", action="store_true", help="--live: only push the store tree built before (OUT/cloud) to the store, no import, build or deploy: after a push that failed"),
        A("--r2-bucket", help="the R2 bucket that keeps the store (reviewer writes, comments, images), bound to the function as DIGA_BUCKET"),
        A("--all-pages", action="store_true", help="also pages nothing has been read on (images and page data)"),
        A("--no-images", action="store_true", help="data only, no page images"), A("--force", action="store_true", help="write everything again"))
    cmd("reviews", purpose.PEOPLE, cmd_reviews, "online reviewers' writes: pull them into the books (comments, answers, proposed fixes as doubts); user NAME makes a password hash; secret makes a session key",
        A("action", choices=["pull", "user", "secret"]), A("name", nargs="?", help="user: the user's name"), A("--password", help="user: this password instead of a random one"),
        A("--from", dest="source_dir", metavar="DIR", help="pull: a copy of the Nextcloud folder (its <slug>/reviews/*.json)"),
        A("--webdav", metavar="URL", help="pull: the folder's WebDAV URL (NC_USER and NC_APP_PASSWORD from the environment)"),
        A("--books", nargs="+", metavar="SLUG", help="pull: only these books"), A("--dry-run", action="store_true", help="pull: say what would be imported"), by=True)
    cmd("comments", common(purpose.PEOPLE), cmd_comments, "comments a person left in the viewer, each with a brief for an agent; --answer ID --text to reply", A("source", nargs="?"),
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
        A("--queue-step", metavar="ID", dest="queue_step", help="queue (again) the book's or project step an answered comment's reach "
          "leaves: one answered before steps were queued, or whose step failed (R127)"),
        A("--work", action="store_true", help="the comments worker: every few seconds, a comments run for each book with comments sent to agents and no run going (R63)"),
        A("--every", type=float, metavar="S", help="--work: seconds between looks (default [comments] every_seconds, 5)"),
        A("--once", action="store_true", help="--work: one look, then stop"), by=True)
    cmd("identity", purpose.DOUBT, cmd_identity, "check identities a table states (total = a + b; r076 = r051 + r055; total >= m + vf), list where they fail", REF,
        A("exprs", nargs="+", metavar="EXPR", help='"totaal = runderen + buffels", "c20 = c01 + ... + c19", "r076 = r051 + r055", "tot >= m + vf", "avg = mean(jan ... dec)", "min <= avg <= max"'),
        A("--tol", help="allowed difference: 1 (absolute) or 0.5%% (of the larger side); default 0, printed figures are exact"),
        A("--rows", metavar="rA..rB", type=argforms.rows, help="only these lines"), A("--cols", metavar="FIRST:LAST", help="group lines: only these columns"),
        A("--flag", action="store_true", help="raise a doubt on each failing cell (found_by identity:EXPR); a rerun settles those that hold now"), by=True)
    cmd("retire", purpose.SETTLE, cmd_retire, "take an element out of use (kept, never deleted)", REF, A("--reason", required=False, default=None),
        A("--dry-run", action="store_true", help="say what would go out of the page's record with it (rows as printed, hand boxes, printed forms, figures) and do nothing"),
        A("--reading", metavar="ID", help="retire one kept reading of the element (a failed trial): recompare, vote and readings leave it out"),
        A("--undo", action="store_true", help="put a retired element back in use"), by=True)
    cmd("split-column", purpose.STRUCTURE, cmd_split_column, "a column printed without rules read as one ('1 4.1 4.0 3.9') set out in the columns it is printed in "
        "(a correction event); or kept as one (--keep-as-one), or moved to the element that holds its block (--moved-to)", REF, A("col"),
        A("--into", metavar="A,B,C", help="the new column ids, left to right"), A("--names", metavar="A,B,C", help="their names (default the ids)"),
        A("--by-space", action="store_true", help="each cell's figures set apart by space, in order (the default)"),
        A("--by-words", action="store_true", help="a cell with fewer figures: each under the column its word on the page stands in"),
        A("--short", choices=("right", "left"), help="a cell with fewer figures: they stand at the right (or left) end"),
        A("--header", action="append", metavar='"^N TEXT = a..b"', help="a printed header cell over the new columns (repeat)"),
        A("--keep-as-one", action="store_true", help="the column is one printed column: record why (--reason), checks raise nothing"),
        A("--moved-to", metavar="REF", help="the column is a block of its own, read as this element: it leaves this table"),
        A("--seen", help="what the page shows"), A("--reason"), by=True)
    cmd("rename-column", purpose.STRUCTURE, cmd_rename_column, "give a column the right name", REF, A("old", nargs="?"), A("new", nargs="?"),
        A("--map", help="several at once: old=new,old=new"), A("--reason", required=True), by=True)
    cmd("drop", common(purpose.STRUCTURE), cmd_drop, "take out a row that is not printed as a row", REF, A("--reason", required=True),
        A("--seen", required=True, help="what the page shows there"),
        A("--through", metavar="ROW", help="drop every row from REF's row through this one"), by=True)
    cmd("unsure", purpose.DOUBT, cmd_unsure, "figure cells where a reader could not make out a character: PaddleOCR-VL's probability of each character on a crop, the page OCR's confidence", REF,
        A("--at-least", type=float, default=0.10, help="a place is unsure when the other characters the model weighed there add up to this (default 0.10)"),
        A("--below", type=float, default=0.80, help="the page OCR's word is unsure under this confidence (default 0.80)"),
        A("--words-only", action="store_true", help="only the page OCR's confidence (no GPU)"), A("--json", action="store_true"))
    cmd("repeat", purpose.STRUCTURE, cmd_repeat, "repeat marks ('the same as above': », \", do., idem): how each is read; or say that one is not a repeat mark, or what it stands for", REF,
        A("--col", help="the marks of this column (with --not or --reset)"), A("--not", dest="no", action="store_true", help="not a repeat mark: it means what it prints"),
        A("--stands-for", metavar="VALUE", help="this cell's mark stands for VALUE"), A("--reset", action="store_true", help="back to dig-a's reading"),
        A("--seen", help="what is literally printed, and what shows it"), by=True)
    cmd("key", purpose.SETTLE, cmd_key, "correct a footnote key set aside beside a figure", REF,
        A("--set", metavar="KEY", help="the key's characters exactly as printed, no bracket added: on the line '3)' or '(3)'; raised between carets: "
          "'^3^', '^1)^', '^a^', '^*^'"),
        A("--remove", action="store_true", help="no key is printed there"),
        A("--respell", metavar="FORM", help="on a table (or a row): every key's spelling made the form a look at the print shows, its "
          "marks unchanged: 'raised bare', 'raised )', 'on the line )', 'on the line ( )' …"),
        A("--as-read", action="store_true", help="with --respell: only the keys a reading wrote in the book's recorded form "
          "(dig-a fact SLUG keys), no look needed"),
        A("--seen", required=True, help="what is literally printed"), by=True)
    cmd("note", purpose.DOUBT, cmd_note, "attach a remark to a cell or row", REF, A("--text", required=True),
        A("--withdraw", metavar="nN", help="withdraw an earlier note (e.g. one put on the wrong cell); --text says why"), CITES, by=True)
    from . import askcli               # R55: coverage-note, gazetteer, ask (docs/queries.md)
    askcli.register(cmd, A)
    cmd("cite", purpose.DOUBT, cmd_cite, "link a doubt or note to the print it rests on (REF --issue iNNN | --note-n N --cites …); BOOK --backfill links explanations that "
        "name a footnote; BOOK --marks: footnote marks linked to their footnotes; BOOK --uncited: explanations naming the print with no citation",
        A("ref", nargs="?", help="an element, or a book (every book when omitted, for --backfill/--marks/--uncited)"), A("--issue"),
        A("--note-n", type=int, metavar="N", help="the note's event number (dig-a log)"), CITES,
        A("--backfill", action="store_true"), A("--marks", action="store_true"), A("--uncited", action="store_true"),
        A("--dry-run", action="store_true", help="with --backfill: what it would link, nothing written (refused with REF --issue)"), A("--list", action="store_true", help="each item, not only the counts"), by=True)
    cmd("issues", common(purpose.DOUBT), cmd_issues, "open doubts", A("source", nargs="?", help="a book, or SLUG/pN, SLUG/pN/PART"),
        A("where", nargs="?", help="pN, pN-M or pN/PART of the book named"),
        A("--page", type=int, action="append", help="only this pdf page (repeatable; to check one element's own arithmetic instead, "
          "`dig-a check SLUG/pN/ELEMENT`, which takes no --page)"), A("--all", action="store_true", help="settled ones too"),
        A("--decided", action="store_true", help="only open doubts that carry a working decision (dig-a decide)"),
        A("--why", metavar="CODE[,CODE]", help="only doubts whose why codes include one of these (dig-a reasons)"),
        A("--use-printed", action="store_true", dest="use_printed", help="only doubts whose value to use is what the cell prints"),
        A("--by-weight", action="store_true", dest="by_weight",
          help="R123.5: the gravest first (how much the figure could change, against itself and its column), each line ending in "
               "'[weight W: why]'; the lines are as without it otherwise"))
    cmd("log", purpose.SEE, cmd_log, "everything that happened to an element", REF)
    cmd("structure", common(purpose.STRUCTURE), cmd_structure, "a table's printed structure (header cells, row roles, spans): show it, --propose one, --apply a file", REF,
        A("--propose", action="store_true", help="propose a structure from the column names, labels and pinned boxes, to review and apply"),
        A("--apply", metavar="FILE", help="apply a structure file (lines '^N text = a..b', 'role rNNN ROLE [wide]', 'span rNNN a..b [centre] [through rMMM]', "
          "'nospan rNNN col', 'brace rNNN through rMMM COL = LABEL', 'indent rNNN COL LEVEL' where the label's box cannot say how far it is "
          "set in (0 flush, 1 one step in, -1 out; '-' clears), 'under rNNN rA..rB' the lines a line stands over as the print shows them "
          "('none': none; '-' clears))"),
        A("--seen", help="with --apply: what the page shows"),
        A("--backfill", action="store_true", help="REF a book: the tables of its done units with no recorded header (R1 backfill), oldest first"),
        A("--limit", type=int, default=10, help="with --backfill: how many to list"), by=True)
    cmd("role", purpose.STRUCTURE, cmd_role, "record what a row is: section, item, data, subtotal, total, carried, mean (an average of other "
        "lines), note, units, head (column heads printed in the body for the lines below it: no data line) ('-' clears)",
        A("ref", metavar="ROW", help="SLUG/pN/ELEMENT/rNNN: the row"),
        A("--as", dest="role", required=True, choices=list(structure.ROLES) + ["-"]), A("--wide", action="store_true", help="its label spans the full width"),
        A("--of", metavar="ROWS", help="with --as mean: the lines it is the mean of, where the print says which (r001..r005, r001,r003): "
          "dig-a check checks it, to the printed last place"),
        A("--through", metavar="ROW", help="every row from REF's row through this one"), A("--reason"), by=True)
    cmd("span", purpose.STRUCTURE, cmd_span, "record one printed value across several columns or down several lines (REF/row/first column), or clear it",
        A("ref", metavar="CELL", help="SLUG/pN/ELEMENT/rNNN/COL: the cell the value is printed in (its first column)"),
        A("--to", metavar="COLUMN", help="the last column it is printed across"),
        A("--down", metavar="ROW", help="the last line it is printed down to (a brace, a figure printed once for several lines)"),
        A("--align", help="centre, left or right, where it matters"),
        A("--seen", required=True, help="what the page shows"), A("--clear", action="store_true"), A("--reason"), by=True)
    from .legend import KINDS as _LEGEND_KINDS
    cmd("legend", purpose.STRUCTURE, cmd_legend, "what the book says its marks mean (a figure in parentheses, '...', a dash, an asterisk, italic type): "
        "its legend, each entry with the book's words and the line that prints them; every cell that carries a mark gets its meaning "
        "from it. SLUG lists, SLUG/pN/ELEMENT shows a table's meanings and the marks no entry covers", SRC,
        A("--add", action="store_true", help="give a mark the meaning the book states (with --mark, --words, --kind, --at)"),
        A("--mark", help="the mark as printed: '( )', '...', '—', '×', '*', or a type: italic, bold"),
        A("--form", help="how it is printed: whole, key (beside a figure), name (beside a name or label: '•Réunion'), wrap, apart, type "
          "(said for you for parentheses, dots, dashes and types)"),
        A("--words", help="what the book says it means, in its words, as printed at --at"),
        A("--kind", action="append", help="one or more of: " + ", ".join(_LEGEND_KINDS)),
        A("--at", help="the line that prints it: SLUG/pN/ELEMENT/ROW (an element of this book or of another edition of it)"),
        A("--through", metavar="ROW", help="with --at: the words go on to this row"),
        A("--scope", help="where it holds: book, an item (m60), pdf pages (179-181), or a table SLUG/pN/ELEMENT (with --column COL); "
          "at most where it is printed (a table's note holds for its table)"),
        A("--column", help="with --scope SLUG/pN/ELEMENT: one column"),
        A("--numbers", help="how a sum reads the figure, when the kinds do not say it: value, negative, none"),
        A("--seen", help="what the print shows there"),
        A("--nowhere", action="store_true", help="nothing in the book or its series explains the mark (with --mark and --looked); "
          "with --scope PAGES, nothing on those pages nor in the book's notes does (a unit's record; the book's step says it for the book)"),
        A("--looked", help="with --nowhere: what was searched, where"),
        A("--shown", action="store_true", help="a meaning no line of the book or its series prints, shown by the book's sums (with --mark; "
          "its kind is adds_nothing, all the sums can show): dig-a measures how many sums close under each reading of the mark and refuses where they do not settle it"),
        A("--remeasure", metavar="Gnnn", help="measure an entry shown by the sums again (tables read or changed since); out of force "
          "where they no longer show it"),
        A("--propose", action="store_true", help="list the stored lines that read as a mark and its meaning, and the key records; writes nothing"),
        A("--drop", metavar="Gnnn", help="an entry does not hold (with --reason)"), A("--reason"), by=True)
    cmd("limit", purpose.PLACE, cmd_limit, "state once what the scan has lost (a column cut at the gutter, a torn corner): a limit of the source kept "
        "as metadata, shown in the viewer and the export; its cells hold only what is printed and are asked of nobody. "
        "SLUG lists them; SLUG --pages … states one; SLUG/pN/ELEMENT --forms FILE holds its cells", REF,
        A("--pages", nargs="+", help="the pdf pages it is on: 56, 56,58, 20-578 or 20-578:even (every even page of the range)"),
        A("--column", metavar="COL", help="the column it takes (that column of every table on those pages)"),
        A("--region", nargs="+", metavar="X0 Y0 X1 Y1", help="or the region of the page it takes, in permille (a cell under it by its pin box)"),
        A("--why", help="what took it from the scan: edge-cut, binding, damaged, faint, not-printed, smudge, rule-hides"),
        A("--what", help="what is still visible, in words ('the leading digits of each figure; the last one to three are cut')"),
        A("--seen", help="what the print shows there, in words; with --whole: that those figures are printed whole"),
        A("--forms", metavar="FILE", help="with SLUG/pN/ELEMENT: one `rNNN FORM` a line (rNNN/COLUMN FORM where several columns are "
          "under a limit): the figure as printed, a '?' for each character lost ('312,74?', '?,???')"),
        A("--whole", metavar="ROWS", help="with SLUG/pN/ELEMENT: rows under the limit whose figure is printed whole (r004,r007)"),
        A("--drop", metavar="Lnnn", help="the limit does not hold (with --reason)"), A("--reason"), by=True)
    cmd("brace", purpose.STRUCTURE, cmd_brace, "record lines a printed mark gathers (a brace, a bracket, a rule; or none where a label is set "
        "once beside its lines): the column the mark stands in, the side it opens to, and what stands at its point. A cell held on the "
        "first line and spanned down (dig-a span … --down) is its point as it is; a label that is no cell of the grid is given here", A("ref", metavar="ROW", help="SLUG/pN/ELEMENT/rNNN: the first line the mark encloses"),
        A("--through", metavar="ROW", help="the last line the mark encloses"),
        A("--mark", action="append", metavar="KIND:COLUMN:SIDE", help="the mark as printed: 'brace:pays:right' (a brace standing in the "
          "pays column, opening right toward its lines; '}' opens left); repeat for a mark on each side of the point; 'none' where the "
          "print sets the label beside its lines with no mark"),
        A("--label", help="the words at the mark's point, where they are no cell of the grid ('TOTAUX.', 'GIROFLE... +', 'Indes')"),
        A("--in", dest="into", metavar="COLUMN", help="the printed column the label stands in, beside the lines' own labels at a level "
          "of its own (TOTAUX. { Quantités / Valeurs in the countries column): the lines do not repeat it"),
        A("--margin", action="store_true", help="the label stands outside every column of the table (left of its outer rule)"),
        A("--out-of", metavar="COLUMN", help="the label is typed today in this column's cell of the first line (TOTAUX. in the goods column): "
          "it is taken out of the grid (its span cleared, the cell emptied, with --seen) and held at the mark's point"),
        A("--figure", action="append", metavar="ROW/COLUMN", help="a figure printed once for the lines the mark encloses (a mean at a brace's "
          "point, set between two lines; one mean for three goods; a decade mean braced over several blocks): it stays in the cell it is "
          "stored in (the line it stands level with, or the one above where it stands between two) and is held for the lines; repeat for "
          "each figure; with --clear: no longer held"),
        A("--of", metavar="ROWS", help="with --figure: the lines the figure is taken over where they are not the enclosed lines themselves "
          "('r006,r013,r019': the TOTAUX Quantités lines of the three goods a brace encloses); left out: the enclosed lines with figures"),
        A("--seen", required=True, help="what the page shows"), A("--clear", action="store_true"), A("--reason"), by=True)
    cmd("applies", purpose.STRUCTURE, cmd_applies, "the lines a label printed once for several lines applies to: its own lines and those "
        "printed for it after them (a good's TOTAUX and Droits perçus lines under its brace's countries); the label and its brace stay "
        "where they are printed. Lists each label with what the page gives for a wider extent (the lines after it that print nothing in "
        "its column, up to the next label at its level or the end of the label it stands inside; the figures held for its lines and taken "
        "over those; which of them sum its own lines); records what an agent says after a look", REF,
        A("--gather", metavar="rFIRST..rLAST", help="the group, by the lines its label is printed beside"),
        A("--through", metavar="ROW", help="with --gather: the last line the label applies to"),
        A("--accept", metavar="IDS", help="'all' or rFIRST..rLAST,…: record the listed proposals as listed"),
        A("--all", action="store_true", help="list every label, also those with nothing proposed"),
        A("--seen", help="what the page shows"), A("--clear", action="store_true"), by=True)
    cmd("wrap", purpose.STRUCTURE, cmd_wrap,"record a name printed over several lines that hold ONE line of figures ('China' / "
        "'22 provinces and Taiwan'): each line stays as printed, with its indent", REF,
        A("--through", metavar="ROW", help="the last printed line of the name"),
        A("--reads", choices=("continues", "part"), help="after a look at the book (its legend, other editions): the lines are one "
          "name (continues), or the later line names a part of the first (part); left out: not said"),
        A("--seen", required=True, help="what the page shows"), A("--clear", action="store_true"), by=True)
    cmd("header", purpose.STRUCTURE, cmd_header, "set or remove printed header cells ('^1 COMMERCE GÉNÉRAL = cg_brut..cg_val')", REF,
        A("--set", action="append", metavar="LINE"), A("--remove", action="append", metavar="LINE"), A("--reason"),
        A("--none", metavar="WHY", help="the table is printed with no column head: say what the page shows"), by=True)
    cmd("usage", common(purpose.HAND_IN), needs.main_sheet, "what each command a unit uses needs, on one sheet generated from the parsers: "
        "required arguments, the forms every command reads alike, the closed lists of codes",
        A("--for", dest="for_", choices=list(needs.SHEETS), default="unit", help="the commands of this kind of run"))
    cmd("do", common(purpose.HAND_IN), cmd_do, "run several dig-a commands in one process (from --file, -c or stdin), sharing caches",
        A("--file", help="file with one dig-a command per line (# comments and blank lines skipped)"),
        A("-c", "--cmd", dest="cmds", action="append", help="one command string to run (repeatable)"),
        A("--stop-on-error", action="store_true", help="stop at the first failing command"),
        A("-q", "--quiet", action="store_true", help="print only failing commands and the final summary"))
    cmd("export", purpose.RESULTS, cmd_export, "write an element as CSV whose rows name where they came from", REF, A("--out", required=True))
    cmd("stale", purpose.RESULTS, cmd_stale, "has the source moved on since these files were exported?", A("files", nargs="+"))
    cmd("render", purpose.RESULTS, cmd_render, "write a readable summary page of a source", SRC)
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
    if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)      # set only in the main thread (main may be called from a thread); Windows has no SIGPIPE
    argv = _dashed_values(list(sys.argv[1:] if argv is None else argv))
    from . import runner
    try:
        argv, as_maintainer = runner.pop_maintainer(argv)
    except DigaError as e:
        print(f"dig-a: {e}", file=sys.stderr)
        return 1
    a = _parse(argv)
    from . import guide as G
    try:
        needs.check(a)
        _named_columns(a)
    except DigaError as e:
        G.log("refusal", cmd=a.cmd, msg=str(e)[:300])
        print(f"dig-a: {e}", file=sys.stderr)
        return 1
    ref0 = _first_ref(a)
    try:
        runner.gate_check(a, argv, as_maintainer)    # R57: a command that changes a book runs inside a harness run (one place, here)
        for h_ in G.check_seen(a.cmd, ref0, getattr(a, "seen", None)) if isinstance(getattr(a, "seen", None), str) else []:
            print(h_, file=sys.stderr)
        rc = a.fn(a)
    except DigaError as e:
        try:
            counts = runner.changes_book(a)
        except Exception:      # noqa: BLE001
            counts = True
        G.log("refusal", cmd=a.cmd, msg=str(e)[:300])
        near = getattr(a, "_near_columns", None)
        if near and re.search(r"column|names no|no cell|no such", str(e)):
            e = DigaError(f"{e} (column '{near[0]}' is no column's id or printed name; did you mean {', '.join(near[1])}? name it by its id)")
        print(f"dig-a: {e}{G.on_refusal(a.cmd, str(e), ref0, counts)}", file=sys.stderr)
        return 1
    if G.in_run() and runner.changes_book(a) and not (isinstance(rc, int) and rc):
        try:                   # R121: where the table stands and what comes next, after every change (cheap; never fails the command)
            nl = G.next_line(ref0)
        except Exception:      # noqa: BLE001
            nl = ""
        if nl:
            print(nl, file=sys.stderr)        # beside the output, never in it (a --json consumer reads stdout)
    return rc if isinstance(rc, int) else 0


def cmd_do(a):
    """Run multiple dig-a commands in a single process, sharing caches and enforcing every rule and gate on each."""
    import contextlib
    import io
    import shlex
    from . import guide as G, runner

    lines: list[str] = []
    if a.cmds:
        lines.extend(a.cmds)
    if a.file:
        p = Path(a.file)
        if not p.is_file():
            raise DigaError(f"no such file: {a.file}")
        lines.extend(p.read_text(encoding="utf-8").splitlines())
    if not lines and not sys.stdin.isatty():
        lines.extend(sys.stdin.read().splitlines())

    ok = err = 0
    for idx, raw in enumerate(lines, 1):
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        try:
            toks = shlex.split(s)
        except ValueError as e:
            err += 1
            print(f"[{idx}] ERR parse: {e}", file=sys.stderr)
            if a.stop_on_error:
                return 1
            continue
        if toks and Path(toks[0]).name in ("dig-a", "diga"):
            toks = toks[1:]
        if not toks:
            continue
        if toks[0] == "do":
            err += 1
            print(f"[{idx}] ERR nested do is not allowed", file=sys.stderr)
            if a.stop_on_error:
                return 1
            continue
        argv = _dashed_values(toks)
        buf = io.StringIO()
        try:
            argv, as_maintainer = runner.pop_maintainer(argv)
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                sub = _parse(argv)
                needs.check(sub)
                _named_columns(sub)
                ref0 = _first_ref(sub)
                runner.gate_check(sub, argv, as_maintainer)
                for h_ in G.check_seen(sub.cmd, ref0, getattr(sub, "seen", None)) if isinstance(getattr(sub, "seen", None), str) else []:
                    print(h_, file=sys.stderr)
                rc = sub.fn(sub)
            out_txt = buf.getvalue().strip()
            if isinstance(rc, int) and rc != 0:
                err += 1
                first = (out_txt.splitlines() or [f"exit {rc}"])[0][:200]
                print(f"[{idx}] ERR {s[:90]} -> {first}", file=sys.stderr)
                if a.stop_on_error:
                    return 1
            else:
                ok += 1
                if not a.quiet:
                    first = (out_txt.splitlines() or ["ok"])[0][:160]
                    print(f"[{idx}] OK {first}")
        except (DigaError, SystemExit) as e:
            err += 1
            msg = str(e) if isinstance(e, DigaError) else (buf.getvalue().strip().splitlines() or [f"exit {e.code}"])[-1]
            G.log("refusal", cmd=toks[0], msg=msg[:300])
            print(f"[{idx}] ERR {s[:90]} -> {msg[:240]}", file=sys.stderr)
            if a.stop_on_error:
                return 1
    print(f"do: {ok} ok, {err} failed")
    return 1 if err else 0


def cmd_proposals(a):
    """R120: the kinds agents proposed where a closed list had none that fit."""
    from . import guide as G
    ps = G.proposals(a.source)
    if a.json:
        print(json.dumps(ps, ensure_ascii=False, indent=1))
        return
    if not ps:
        say("no kinds proposed")
        return
    groups: dict = {}
    for p_ in ps:
        groups.setdefault((p_["list"], p_["name"].lower()), []).append(p_)
    for (lst, name), xs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        say(f"{lst}: {xs[0]['name']} ({len(xs)}x): {xs[0]['means']}", *(f"    {x['ref']} {x.get('issue') or ''} {str(x.get('at'))[:16]}" for x in xs[:5]))


def _named_columns(a) -> None:
    for k in ("ref", "where"):
        v = getattr(a, k, None)
        many = isinstance(v, list)
        out = []
        for r in (v if many else [v]):
            if isinstance(r, str) and re.fullmatch(r"[\w.-]+/p\d+/[^/@]+/[^/]+/[^/]+", r):
                ref = Ref.parse(r)
                try:
                    el = Element(Ref(ref.slug, ref.page, ref.element))
                    cols = el.state()["columns"] if el.exists() else None
                except Exception:          # noqa: BLE001
                    cols = None
                if cols:
                    if ref.col not in {c["id"] for c in cols}:
                        got = structure.resolve_column(ref.col, cols)
                        if got:
                            ref.col = got
                            r = str(ref)
                        elif len(argforms.column_exact(ref.col, cols)) > 1:
                            argforms.column(ref.col, cols, f"{ref.slug}/p{ref.page}/{ref.element}")
                        elif argforms.column_near(ref.col, cols):
                            a._near_columns = (ref.col, argforms.column_near(ref.col, cols))
            out.append(r)
        if v is not None:
            setattr(a, k, out if many else out[0])


def _first_ref(a) -> str | None:
    """The table a command acts on, as SLUG/pN/ELEMENT[/ROW[/COL]], when it names one."""
    for k in ("ref", "source", "target"):
        v = getattr(a, k, None)
        if isinstance(v, list):
            v = v[0] if v else None
        if isinstance(v, str) and re.match(r"[\w.-]+/p\d+/", v):
            return v
    return None


def _parse(argv):
    """The parser, with a way out shown when a closed list refuses a value (R120): a kind that does not fit is worse than a new one."""
    import contextlib
    import io
    buf = io.StringIO()
    if argv[:1] == ["cost"]:
        return argparse.Namespace(cmd="cost", rest=argv[1:], fn=lambda a: __import__("diga.cost", fromlist=["main"]).main(a.rest))
    try:
        with contextlib.redirect_stderr(buf):
            return parser().parse_args(argv)
    except SystemExit as e:
        err = buf.getvalue()
        sys.stderr.write(err)
        if e.code == 2:
            from . import guide as G
            G.log("refusal", cmd=next((t for t in argv if not t.startswith("-")), ""), msg=(err.strip().splitlines() or [""])[-1][:300])
        if "invalid choice" in err and "argument cmd" not in err and "argument action" not in err:
            sys.stderr.write("dig-a: none of the listed values fits? Do not pick the nearest one. Where the command takes "
                             "--propose, give your own: --propose \"name: what it means\" (it is recorded as such and collected so "
                             "the list can grow); otherwise record what is true with `dig-a flag REF --why other --reason \"…\"`.\n")
        raise


if __name__ == "__main__":
    sys.exit(main())
