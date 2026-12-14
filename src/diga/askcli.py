"""R55 commands: `coverage-note`, `gazetteer`, `ask` (docs/queries.md). Registered by cli.parser()."""
from __future__ import annotations

import json
from pathlib import Path

from . import ask, covnotes, gazetteer, geo, lib, numfmt, purpose
from .lib import DigaError


def say(*lines):
    for l in lines:
        print(l, flush=True)


def _dump(x):
    print(json.dumps(x, ensure_ascii=False, indent=1))


# ---- coverage-note ------------------------------------------------------------------------------------------------------------

def cmd_coverage_note(a):
    """Coverage notes: list, --backfill from the footnotes' words, --add one by hand, --confirm / --reject / --revise."""
    ref = lib.Ref.parse(a.ref)
    slug = ref.slug
    if a.backfill:
        pages = [ref.page] if ref.page else (list(range(a.pages[0], a.pages[-1] + 1)) if a.pages else None)
        r = covnotes.propose(slug, pages, write=not a.dry_run, by=lib.who(a.by) if not a.dry_run else "dry run")
        with_cells = sum(1 for p in r["proposed"] if p["applies_to"])
        say(f"{slug}: {r['footnotes']} footnote lines, {r['coverage_like']} speak of an area or territory; {len(r['proposed'])} "
            f"{'would be' if a.dry_run else ''} proposed as coverage notes ({with_cells} with the cells that carry their mark), "
            f"{r['already']} had one ({r.get('revised', 0)} of those proposals re-pointed at the cells now marked), {len(r['unstructured'])} left to an agent (refresh item `coverage`)")
        for p in r["proposed"][: (None if a.list else 12)]:
            say("  " + covnotes.describe({**p, "id": "new", "status": "proposed"}))
        if a.list:
            for n in r["unstructured"]:
                say(f"  unstructured: {n['ref']}/{n['row']} ({n['mark']}) {n['text'][:140]}")
        return
    if a.confirm or a.reject:
        cid = a.confirm or a.reject
        covnotes.check(slug, cid, bool(a.confirm), lib.who(a.by), a.how)
        say(f"{slug}:{cid} {'confirmed' if a.confirm else 'rejected'}")
        return
    if a.add or a.revise:
        if not a.seen:
            raise DigaError("say what the print says (--seen \"…\"): a coverage note rests on the words printed")
        parsed = {"includes": a.includes or [], "excludes": a.excludes or [], "frontiers": a.frontiers, "from": a.date_from, "to": a.date_to}
        app = []
        for t in a.applies_to or []:
            r = lib.Ref.parse(t).need("page", "element")
            from .element import Element, label_of
            st = Element(lib.Ref(r.slug, r.page, r.element)).must_exist().state()
            if r.row and r.row not in st["rows"]:
                raise DigaError(f"{t}: no such row")
            app.append({"ref": str(lib.Ref(r.slug, r.page, r.element)), "row": r.row, "col": r.col,
                        "label": label_of(st["columns"], st["rows"][r.row], numfmt.of(r.slug)) if r.row else (st.get("name") or r.element),
                        **({"year": a.year} if a.year else {})})
        if a.revise:
            covnotes.revise(slug, a.revise, lib.who(a.by), applies_to=app or None, says=a.says, **{k: (v or None) for k, v in parsed.items()})
            say(f"{slug}:{a.revise} revised")
            return
        if not ref.element or not ref.row:
            raise DigaError("--add on the note's source: the footnote or text line that prints it (slug/pN/footnotes/rNNN)")
        from . import cite
        from .element import Element
        el = Element(lib.Ref(ref.slug, ref.page, ref.element)).must_exist()
        st = el.state()
        c = cite.parse(el.ref, st, f"fn:{ref}" if cite.FN_EL.match(ref.element) else str(ref), st.get("name"))
        src = {"ref": c["ref"], "row": c["row"], "mark": c.get("mark"), "page": c["page"], "text": a.seen}
        rec = covnotes.add(slug, src, app, parsed, lib.who(a.by), status="confirmed", src="agent", says=a.says, cites=[c])
        say(f"{slug}:{rec['id']} " + covnotes.describe({**rec, "slug": slug}))
        return
    ns = list(covnotes.notes(slug).values())
    if ref.page:
        ns = [n for n in ns if n["source"].get("page") == ref.page or any(x["ref"].startswith(f"{slug}/p{ref.page}/") for x in n.get("applies_to") or [])]
    if a.name:
        k = covnotes.norm(a.name)
        ns = [n for n in ns if any(k in covnotes.norm(x.get("label")) for x in n.get("applies_to") or [])]
    if a.json:
        _dump(ns)
        return
    by = {s: sum(1 for n in ns if n["status"] == s) for s in covnotes.STATUSES}
    say(f"{slug}: {len(ns)} coverage notes ({by['proposed']} proposed, {by['confirmed']} confirmed, {by['rejected']} rejected)")
    for n in ns[: (None if a.list else 30)]:
        say("  " + covnotes.describe(n))


# ---- gazetteer ----------------------------------------------------------------------------------------------------------------

def cmd_gazetteer(a):
    """Names by date: look a printed name up (NAME [--date] [--book]), --put an entry from a JSON file, --list, --show ID."""
    if a.put:
        data = json.loads(Path(a.put).read_text(encoding="utf-8"))
        for e in data if isinstance(data, list) else [data]:
            rec = gazetteer.put(e, lib.who(a.by))
            ac = gazetteer.area_check(rec["entry"])
            say(f"gazetteer {rec['id']} (event {rec['n']})" + (f": area check {ac.get('diff_pct'):+.2f} % ({ac['verdict']})" if ac and ac.get("diff_pct") is not None
                                                         else f": {ac['verdict']}" if ac else ": no polygon features (recipe)"))
        return
    es = gazetteer.entries()
    if a.show:
        e = es.get(a.show)
        if not e:
            raise DigaError(f"no gazetteer entry {a.show}")
        _dump({**e, "area_check": gazetteer.area_check(e)})
        return
    if a.name:
        hits = gazetteer.lookup(a.name, a.date, lib.source(a.book)["slug"] if a.book else None)
    else:
        hits = list(es.values())
    if a.json:
        _dump([{**h, "area_check": gazetteer.area_check(h)} for h in hits])
        return
    if not hits:
        say(f"no gazetteer entry for '{a.name}'" + (f" at {a.date}" if a.date else "") + ": write one (dig-a gazetteer --put FILE; docs/queries.md)")
    for e in hits:
        ac = gazetteer.area_check(e)
        v = e.get("valid") or {}
        names = "; ".join(f"{p['name']} ({p.get('book') or '-'})" for p in e.get("printed") or [])
        pol = e.get("polygon") or {}
        say(f"{e['id']} v{e['version']}: {e['name']} [{e['kind']}], valid {v.get('from') or '?'} → {v.get('to') or '?'}",
            f"  printed: {names}",
            f"  polygon: {pol.get('dataset') or ''} {', '.join(pol.get('features') or [])}" + (f" recipe: {pol['recipe'][:120]}" if pol.get("recipe") else "")
            + (f"; area check {ac['diff_pct']:+.2f} % ({ac['verdict']})" if ac and ac.get("diff_pct") is not None else ""))


# ---- ask ----------------------------------------------------------------------------------------------------------------------

def cmd_ask(a):
    """R55: the evidence for a question (QUESTION --ref REF), or store an answer (--answer FILE), or --stale / --list / --show ID."""
    if a.template:
        _dump(ask.TEMPLATE)
        return
    if a.stale or a.list:
        al = ask.answers()
        n = 0
        for aid, x in sorted(al.items()):
            st = ask.stale(x)
            if a.stale and not st:
                continue
            n += 1
            say(f"{aid} v{x['versions']} {'STALE' if st else 'up to date'}: {x['question']}")
            for s in st[:6]:
                say(f"    {s}")
        if a.stale:
            say(f"{n} stale of {len(al)} answers" + ("; redo the changed part and store again (--answer FILE): the new version records what changed" if n else ""))
        return
    if a.show:
        if a.json:
            _dump(ask.view(a.show))
        else:
            vs = ask.versions(a.show)
            if not vs:
                raise DigaError(f"no answer {a.show}")
            say(ask.render(vs[-1]))
            st = ask.stale(vs[-1])
            say("STALE: " + "; ".join(st) if st else "up to date")
        return
    if a.answer:
        data = json.loads(Path(a.answer).read_text(encoding="utf-8"))
        if a.question and not data.get("question"):
            data["question"] = a.question
        if a.ref and not data.get("records"):
            data["records"] = a.ref
        rec = ask.store(data, lib.who(a.by), file_gaps=not a.no_gaps)
        ac = (rec.get("polygon") or {}).get("area_check") or {}
        say(f"answer {rec['id']} v{rec['n']} stored: {len(rec['claims'])} claims, {sum(len(c['cites']) for c in rec['claims'])} cites on the print, "
            f"{len(rec['depends_on'])} things it depends on" + (f"; area check {ac['diff_pct']:+.2f} % ({ac['verdict']})" if ac.get("diff_pct") is not None else "")
            + (f"; gaps filed as complaints {', '.join(g['complaint'] for g in rec['gaps'] if g.get('complaint'))}" if rec["gaps"] else ""),
            f"  read it: {ask.root() / (rec['id'] + '.md')}")
        return
    if not a.question and not a.ref:
        raise DigaError("ask a question: dig-a ask \"QUESTION\" --ref BOOK/pN/ELEMENT/rNNN [--name NAME] [--date YEAR]")
    ev = ask.evidence(a.question or "", a.ref or [], a.name, a.date, a.max)
    if a.json:
        _dump(ev)
        return
    say(f"question: {ev['question']}")
    for r in ev["records"]:
        say(f"record {r['ref']} v{r['version']} ({r['name'] or r['element']}): {r['label']!r}",
            "  cells: " + "; ".join(f"{k}={v}" for k, v in r["cells"].items() if (v or "").strip())[:400])
        for f in r["footnotes"]:
            say(f"  footnote ({f.get('mark')}) at {f['at']}: " + (f"{f.get('ref')}/{f.get('row')}: {str(f.get('text'))[:200]}" if not f.get("missing") else "not found"))
        for c in r["coverage"]:
            say(f"  coverage {c['id']}: {c['says']}")
    say(f"same book, the name elsewhere ({len(ev['same_book'])}):")
    for h in ev["same_book"]:
        say(f"  {h['ref']} [{h['element']}]: {h['text'][:160]}" + (f"\n      … {h['context'][:300]}" if h.get("context") else ""))
    say(f"other books ({len(ev['other_books'])}):")
    for h in ev["other_books"]:
        say(f"  {h['ref']} [{h['element']}]: {h['text'][:160]}")
    say(f"gazetteer ({len(ev['gazetteer'])}):")
    for g in ev["gazetteer"]:
        ac = g.get("area_check") or {}
        say(f"  {g['id']}: {g['name']} valid {(g.get('valid') or {}).get('from')} → {(g.get('valid') or {}).get('to')}"
            + (f"; area check {ac['diff_pct']:+.2f} %" if ac.get("diff_pct") is not None else ""))
    for x in ev["answers"]:
        say(f"earlier answer {x['id']}{' (STALE)' if x['stale'] else ''}: {x['question']}")
    say(f"geodata here: {', '.join(k for k, v in ev['geo'].items() if v) or 'none'}", ev["how"])


def register(cmd, A):
    cmd("coverage-note", purpose.MAP, cmd_coverage_note,
        "what a printed name/row/footnote includes or excludes, from/to when (docs/queries.md). BOOK lists; BOOK --backfill proposes them "
        "from the footnotes' words; FOOTNOTE-REF --add --includes … --seen …; BOOK --confirm cvNNN | --reject cvNNN --how …",
        A("ref", help="a book, a page (slug/pN) or, with --add, the footnote or text line that prints the note"),
        A("--backfill", action="store_true"), A("--dry-run", action="store_true"), A("--pages", type=int, nargs="+"),
        A("--add", action="store_true"), A("--revise", metavar="cvNNN"), A("--confirm", metavar="cvNNN"), A("--reject", metavar="cvNNN"),
        A("--how", help="why confirmed or rejected"), A("--includes", action="append"), A("--excludes", action="append"),
        A("--frontiers", metavar="YEAR"), A("--from", dest="date_from", metavar="YYYY[-MM-DD]"), A("--to", dest="date_to", metavar="YYYY[-MM-DD]"),
        A("--says", help="what else it says, in words"), A("--applies-to", action="append", metavar="REF", help="the row or cell it defines (repeatable)"),
        A("--year", help="with --applies-to: the year(s) of the marked figures"), A("--seen", help="the words printed"),
        A("--name", help="list: only notes on rows with this name"), A("--list", action="store_true"), A("--json", action="store_true"), by=True)
    cmd("gazetteer", purpose.MAP, cmd_gazetteer,
        "names by date: NAME [--date YEAR] [--book SLUG] looks a printed name up; --put FILE adds or revises entries (JSON); --show ID",
        A("name", nargs="?"), A("--date"), A("--book"), A("--put", metavar="FILE"), A("--show", metavar="ID"), A("--json", action="store_true"), by=True)
    cmd("ask", purpose.RESULTS, cmd_ask,
        "a question to the library: \"QUESTION\" --ref REF prints the evidence (--json for agents); --answer FILE stores an answer "
        "(claims citing pages, polygon with the area check, open points, gaps filed as complaints); --stale, --list, --show ID, --template",
        A("question", nargs="?"), A("--ref", action="append", help="the record asked about: BOOK/pN/ELEMENT/rNNN (repeatable)"),
        A("--name", action="append", help="a name to look up besides the records' labels"), A("--date", help="YYYY: the date the record is for"),
        A("--answer", metavar="FILE"), A("--no-gaps", action="store_true", help="do not file the gaps as complaints (tests)"),
        A("--stale", action="store_true"), A("--list", action="store_true"), A("--show", metavar="ID"), A("--template", action="store_true"),
        A("--max", type=int, default=40), A("--json", action="store_true"), by=True)
