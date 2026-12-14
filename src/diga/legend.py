from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field

from . import lib

FORMS = ("whole", "wrap", "apart", "key", "name", "type")
TYPES = ("italic", "bold", "smallcaps")
KINDS = {
    "component": "a part of a total printed with it",
    "not_counted": "printed, not counted in the totals",
    "not_available": "no figure: data not available",
    "nil": "none, or less than half the unit",
    "not_applicable": "no figure: the entry does not apply",
    "estimate": "an estimated figure",
    "provisional": "a provisional figure",
    "unofficial": "an unofficial figure",
    "approximate": "a rounded or approximate figure",
    "negative": "the figure's negative",
    "new": "newly included",
    "other": "as the book's words say",
    "adds_nothing": "adds nothing in the sums: what they show, not what the book says (none or not available alike)",
}
SHOWN_KINDS = ("adds_nothing",)
NUMBERS = ("value", "negative", "none")
KIND_NUMBERS = {"component": "value", "estimate": "value", "provisional": "value", "unofficial": "value", "approximate": "value",
                "new": "value", "negative": "negative", "not_counted": "none", "not_available": "none", "nil": "none",
                "not_applicable": "none", "adds_nothing": "none"}
LEVELS = ("column", "element", "item", "pages", "book")
DOTS = re.compile(r"(?:\.\s*){2,}|…|⋯")
DASHES = "-–—−‒―"
DASH = re.compile(f"[{DASHES}]+")
LETTER = re.compile(r"[^\W\d_]")
NOTE_ROLES = ("notes", "footnotes", "note")


@dataclass(frozen=True)
class Mark:
    form: str
    text: str

    def key(self) -> str:
        return f"{self.form}:{self.text}"

    def say(self) -> str:
        return self.text if self.form != "type" else f"{self.text} type"


@dataclass(frozen=True)
class Scope:
    level: str
    item: str | None = None
    pages: tuple = ()
    ref: str | None = None
    col: str | None = None

    def say(self) -> str:
        if self.level == "book":
            return "the book"
        if self.level == "item":
            return f"item {self.item}"
        if self.level == "pages":
            return "pdf " + ", ".join(map(str, self.pages))
        if self.level == "element":
            return str(self.ref)
        return f"{self.ref} column {self.col}"


@dataclass(frozen=True)
class Entry:
    id: str
    mark: Mark
    words: str | None
    kinds: tuple
    at: str | None
    scope: Scope
    numbers: str
    edition: str | None = None
    looked: str | None = None
    seen: str = ""
    by: str = ""
    when: str = ""
    basis: str = "printed"
    evidence: dict | None = None
    holds: bool = True
    why_not: str = ""

    def nowhere(self) -> bool:
        return self.basis == "nowhere"

    def shown(self) -> bool:
        return self.basis == "shown"

    def view(self) -> dict:
        d = asdict(self)
        d["mark"] = self.mark.text
        d["form"] = self.mark.form
        d["scope"] = {k: v for k, v in asdict(self.scope).items() if v not in (None, ())}
        d["kinds"] = list(self.kinds)
        d["means"] = "; ".join(KINDS[k] for k in self.kinds) if self.kinds else None
        if self.shown():
            d["evidence"] = {k: v for k, v in (self.evidence or {}).items() if k != "tables"}
            d["evidence"]["tables"] = len((self.evidence or {}).get("tables") or {})
            d["inferred"] = inferred(self)
        return d


@dataclass(frozen=True)
class Meaning:
    entry: str
    mark: str
    form: str
    words: str | None
    kinds: tuple
    at: str | None
    edition: str | None
    scope: str
    basis: str = "printed"
    inferred: str | None = None

    def view(self) -> dict:
        d = asdict(self)
        d["kinds"] = list(self.kinds)
        d["means"] = "; ".join(KINDS[k] for k in self.kinds) if self.kinds else None
        return d


def path(slug: str):
    return lib.source_dir(slug) / "legend.jsonl"


def normal_text(form: str, text: str) -> str:
    t = " ".join(str(text or "").split())
    if form == "wrap":
        return "[ ]" if t.replace(" ", "") in ("[]",) else "( )"
    if form == "apart":
        return "[( )]"
    if form == "type":
        return t.lower()
    if DOTS.fullmatch(t):
        return "..."
    if DASH.fullmatch(t):
        return "—"
    return t


def mark_of(text: str, form: str | None = None) -> Mark:
    t = " ".join(str(text or "").split())
    if not t:
        raise lib.DigaError("--mark is the mark as the book prints it: '( )', '...', '—', '×', '*', or a type: italic, bold")
    if form is None:
        if t.replace(" ", "") in ("()", "[]"):
            form = "wrap"
        elif t.lower() in TYPES:
            form = "type"
        elif DOTS.fullmatch(t) or DASH.fullmatch(t):
            form = "whole"
        else:
            raise lib.DigaError(f"--mark {t!r}: say how it is printed with --form: whole (the cell is the mark: '×'), key (set beside "
                                 f"a figure: '*'), name (set beside a name or label: '•Réunion'), wrap (around a figure: '( )'), apart (a "
                                 f"count held beside the figure: '[( )]'), type")
    if form not in FORMS:
        raise lib.DigaError(f"--form {form}: one of {', '.join(FORMS)}")
    if form == "type" and t.lower() not in TYPES:
        raise lib.DigaError(f"--form type takes one of {', '.join(TYPES)}, not {t!r}")
    return Mark(form, normal_text(form, t))


def _scope(d: dict) -> Scope:
    return Scope(level=d.get("level", "book"), item=d.get("item"), pages=tuple(d.get("pages") or ()), ref=d.get("ref"), col=d.get("col"))


def basis_of(e: dict) -> str:
    if e.get("basis"):
        return e["basis"]
    if e.get("words") is None:
        return "nowhere"
    return "series" if e.get("edition") else "printed"


def parse_entry(e: dict, measured: dict | None = None) -> Entry:
    m = e.get("mark") or {}
    ev = (measured or {}).get("evidence") or e.get("evidence")
    holds, why = True, ""
    if measured is not None:
        holds = measured["evidence"].get("chosen") == (e.get("numbers") or "none")
        why = measured.get("why") or ("" if holds else f"the sums now show it {measured['evidence'].get('chosen')}")
    return Entry(id=e["id"], mark=Mark(m.get("form", "whole"), m.get("text", "")), words=e.get("words"), kinds=tuple(e.get("kinds") or ()),
                 at=e.get("at"), scope=_scope(e.get("scope") or {}), numbers=e.get("numbers") or "none", edition=e.get("edition"),
                 looked=e.get("looked"), seen=e.get("seen") or "", by=e.get("by") or "", when=e.get("when") or "", basis=basis_of(e),
                 evidence=ev, holds=holds, why_not=why)


_CACHE: dict = {}


def entries(slug: str) -> list[Entry]:
    p = path(slug)
    try:
        key = (str(p), p.stat().st_mtime_ns, p.stat().st_size)
    except OSError:
        return []
    if key not in _CACHE:
        events = lib.read_jsonl(p)
        gone = {e["id"] for e in events if e.get("event") == "drop"}
        measured = {e["id"]: e for e in events if e.get("event") == "measure"}
        _CACHE[key] = [parse_entry(e, measured.get(e["id"])) for e in events if e.get("event") == "entry" and e["id"] not in gone]
    return _CACHE[key]


def numbers_of(kinds, stated: str | None = None) -> str:
    if stated:
        if stated not in NUMBERS:
            raise lib.DigaError(f"--numbers {stated}: one of {', '.join(NUMBERS)} (how a sum reads the figure)")
        return stated
    got = {KIND_NUMBERS[k] for k in kinds if k in KIND_NUMBERS}
    if len(got) > 1:
        raise lib.DigaError(f"the kinds {', '.join(kinds)} read the figure two ways ({', '.join(sorted(got))}): say which with --numbers")
    return got.pop() if got else "none"


def _item_chain(el) -> list[str]:
    from . import items
    try:
        p = items.part_of(el)
    except Exception:          # noqa: BLE001
        return []
    out = []
    known = None
    it = p.get("item") if p else None
    while it and it not in out:
        out.append(it)
        if known is None:
            known = items.items(el.ref.slug)
        it = (known.get(it) or {}).get("parent")
    return out


def _rank(e: Entry, el, chain: list[str], col: str | None = None) -> int | None:
    s = e.scope
    if s.level == "book":
        return 4
    if s.level == "pages":
        return 3 if el.ref.page in s.pages else None
    if s.level == "item":
        return 2 if s.item in chain else None
    if s.level == "element":
        return 1 if s.ref == str(el.ref) else None
    if s.level == "column":
        return 0 if s.ref == str(el.ref) and (col is None or s.col == col) else None
    return None


def _narrow(found: dict, e: Entry, r: int, k: str) -> None:
    if k not in found or r < found[k][0]:
        found[k] = (r, e)


def in_force(el, ents: list[Entry] | None = None, col: str | None = None) -> dict[str, Entry]:
    ents = entries(el.ref.slug) if ents is None else ents
    if not ents:
        return {}
    chain = _item_chain(el) if any(e.scope.level == "item" for e in ents) else []
    found: dict = {}
    for e in ents:
        if (e.scope.level == "column" and col is None) or not e.holds:
            continue
        r = _rank(e, el, chain, col)
        if r is not None:
            _narrow(found, e, r, e.mark.key())
    return {k: e for k, (_, e) in found.items()}


def type_of(marked: str | None) -> str | None:
    if not marked:
        return None
    from . import markup
    try:
        nodes = markup.parse(marked)
    except Exception:          # noqa: BLE001
        return None
    nodes = [n for n in nodes if not (isinstance(n, str) and not n.strip())]
    if len(nodes) != 1 or not isinstance(nodes[0], tuple) or nodes[0][0] not in TYPES:
        return None
    return nodes[0][0]


def cell_marks(text, key=None, marked=None) -> list[Mark]:
    from . import marks, printed
    t = " ".join(str(text or "").split())
    out = []
    if re.fullmatch(r"\(\s*\)|\[\s*\]", t):
        out.append(Mark("wrap", "[ ]" if t.startswith("[") else "( )"))
    elif t and not re.search(r"\d", t) and not LETTER.search(t) and len(t) <= 6 and "?" not in t and "▣" not in t:
        out.append(Mark("whole", normal_text("whole", t)))
    p = printed.read(t, marked=marked)
    if p.bracket:
        out.append(Mark("wrap", p.bracket))
    if p.apart:
        out.append(Mark("apart", "[( )]"))
    if p.type:
        out.append(Mark("type", p.type))
    out += [Mark("key", m) for m in marks.tokens(key)]
    return out


def _has_key(e: Entry, text: str) -> bool:
    m = e.mark.text
    if not m or LETTER.fullmatch(m) or m.isdigit():
        return False
    t = str(text or "").strip()
    return (t.startswith(m) and re.match(r"\s*[-−]?\d", t[len(m):]) is not None) or (t.endswith(m) and re.search(r"\d\s*$", t[:-len(m)]) is not None)


def is_figure_cell(v, fmt) -> bool:
    from . import numfmt
    t = " ".join(str(v or "").split())
    return bool(re.search(r"\d", t)) and numfmt.is_figure(t, fmt)


def _beside_name(e: Entry, text: str, fmt) -> bool:
    m = e.mark.text
    t = " ".join(str(text or "").split())
    if not m or LETTER.search(m) or re.search(r"\d", m) or not LETTER.search(t) or is_figure_cell(t, fmt):
        return False
    return (t.startswith(m) and LETTER.match(t[len(m):].lstrip()) is not None) or (t.endswith(m) and LETTER.search(t[:-len(m)].rstrip()[-1:]) is not None)


def meanings(el, st: dict, ents: list[Entry] | None = None) -> dict[tuple, list[Meaning]]:
    ents = entries(el.ref.slug) if ents is None else ents
    if not ents:
        return {}
    marked = st.get("marked") or {}
    try:
        keys = el.keys(st)
    except Exception:          # noqa: BLE001
        keys = {}
    from . import numfmt
    fmt = numfmt.of(el.ref.slug)
    figcols = _figure_columns(st, fmt)
    whole = in_force(el, ents)
    cols = {e.scope.col for e in ents if e.scope.level == "column" and e.scope.ref == str(el.ref)}
    per_col = {c: in_force(el, ents, c) for c in cols}
    out: dict = {}
    for rid, cells in st["rows"].items():
        for c, v in cells.items():
            force = per_col.get(c, whole)
            got = []
            figure = c in figcols and is_figure_cell(v, fmt)
            for m in cell_marks(v, keys.get((rid, c)), marked.get((rid, c))):
                e = force.get(m.key())
                if e is not None and e not in got and (m.form != "type" or figure):
                    got.append(e)
            for e in force.values():
                if e not in got and (e.mark.form == "key" and _has_key(e, v) or e.mark.form == "name" and _beside_name(e, v, fmt)):
                    got.append(e)
            if got:
                out[(rid, c)] = [_meaning(e) for e in got]
    return out


def _meaning(e: Entry) -> Meaning:
    return Meaning(entry=e.id, mark=e.mark.say(), form=e.mark.form, words=e.words, kinds=e.kinds, at=e.at, edition=e.edition,
                   scope=e.scope.say(), basis=e.basis, inferred=inferred(e) if e.shown() else None)


def inferred(e: Entry) -> str:
    from . import shown
    ev = e.evidence or {}
    out = (f"not printed: inferred from the book's sums, which show the mark {shown.SAY.get(e.numbers, e.numbers)} in them, not whether it "
           f"is none or not available"
           + (f" ({shown.say(ev)}; measured {str(ev.get('when') or '')[:10]})" if ev.get("readings") else ""))
    return out + (f"; no longer shown: {e.why_not}" if not e.holds else "")


def _figure_columns(st: dict, fmt) -> set:
    from . import numfmt
    out = set()
    cols = [c["id"] for c in st["columns"]]
    for c in cols[1:]:
        figs = words = 0
        for cells in st["rows"].values():
            v = str(cells.get(c) or "").strip()
            if not v:
                continue
            if re.search(r"\d", v) and numfmt.is_figure(v, fmt):
                figs += 1
            elif LETTER.search(v):
                words += 1
        if figs >= 3 and figs > words:
            out.add(c)
    return out


def _not_a_legend_mark(slug: str, fmt) -> set:
    return {m for m, _ in fmt.parts}


def _note_keys(el, st: dict) -> set:
    from . import cite
    try:
        return {str(k) for k in cite.note_keys(el, st)}
    except Exception:          # noqa: BLE001
        return set()


def used(el, st: dict) -> dict[str, dict]:
    from . import marks, numfmt, repeats
    fmt = numfmt.of(el.ref.slug)
    try:
        rep = repeats.marks_of(el.ref.slug)
    except Exception:          # noqa: BLE001
        rep = ()
    own = _not_a_legend_mark(el.ref.slug, fmt)
    keys = None
    marked = st.get("marked") or {}
    figcols = _figure_columns(st, fmt)
    out: dict = {}
    for rid, cells in st["rows"].items():
        for c, v in cells.items():
            t = " ".join(str(v or "").split())
            if not t:
                continue
            for m in cell_marks(t, None, marked.get((rid, c))):
                if m.form == "whole" and (c not in figcols or repeats.is_mark(t, rep) or t in own or marks.tokens(t)):
                    continue
                if m.form == "type" and (c not in figcols or not is_figure_cell(t, fmt) or role_of(st, rid) in TYPE_ROLES):
                    continue
                if m.form == "wrap" and re.fullmatch(r"[(\[]\s*\d{1,3}\s*[)\]]", t):
                    keys = _note_keys(el, st) if keys is None else keys
                    if re.sub(r"\D", "", t) in keys:
                        continue
                x = out.setdefault(m.key(), {"mark": m, "cells": []})
                x["cells"].append(f"{rid}/{c}")
    return {k: x for k, x in out.items() if x["mark"].form != "whole" or x["mark"].text in ("...", "—") or len(x["cells"]) >= 2}


TYPE_ROLES = ("total", "subtotal", "carried", "mean", "section", "head", "units", "note")


def role_of(st: dict, rid: str) -> str | None:
    return ((st.get("roles") or {}).get(rid) or {}).get("role")


def made(slug: str) -> bool:
    return any(e.scope.level == "book" for e in entries(slug))


CONVENTION = {"wrap:( )": "( )", "type:italic": "italic", "type:bold": "bold"}


def _said_nowhere(el, st: dict) -> set:
    from . import printrefs
    try:
        cv = printrefs.convention_refs(el, st, printrefs.recorded(el))
    except Exception:          # noqa: BLE001
        return set()
    names = {x["mark"] for x in cv if x.get("status") == "none"}
    return {k for k, n in CONVENTION.items() if n in names}


def unexplained(el, st: dict | None = None, ents: list[Entry] | None = None) -> list[dict]:
    st = el.state() if st is None else st
    if st.get("kind") != "table":
        return []
    ents = entries(el.ref.slug) if ents is None else ents
    force = in_force(el, ents)
    cols = {e.scope.col for e in ents if e.scope.level == "column" and e.scope.ref == str(el.ref)}
    nowhere = _said_nowhere(el, st)
    out = []
    for k, x in sorted(used(el, st).items()):
        if k in nowhere:
            continue
        cells = [c for c in x["cells"] if k not in (in_force(el, ents, c.split("/")[1]) if c.split("/")[1] in cols else force)]
        if cells:
            out.append({"mark": x["mark"].say(), "form": x["mark"].form, "cells": cells, "n": len(cells)})
    return out


def uncarried(el, st: dict | None = None, ents: list[Entry] | None = None) -> list[dict]:
    st = el.state() if st is None else st
    if st.get("kind") != "table":
        return []
    ents = entries(el.ref.slug) if ents is None else ents
    narrow = [e for e in in_force(el, ents).values() if e.scope.level != "book" and not e.nowhere() and not e.shown()]
    if not narrow:
        return []
    have = meanings(el, st, ents)
    carried = {m.entry for ms in have.values() for m in ms}
    return [{"entry": e.id, "mark": e.mark.say(), "words": e.words, "at": e.at} for e in narrow if e.id not in carried]


def mean_lines(el, st: dict, cells: list[str]) -> dict[str, dict]:
    from . import checks, numfmt
    rows = {c.split("/")[0] for c in cells}
    try:
        rels = checks.table_sums(st, numfmt.of(el.ref.slug, el.ref))
    except Exception:          # noqa: BLE001
        return {}
    return {r["total"]: r for r in rels if r.get("of") == "mean" and not r.get("recorded") and r.get("axis") == "rows" and r["total"] in rows}


def problems_fix(el, u: dict, st: dict | None = None) -> str:
    m = u["mark"].replace(" type", "")
    means = mean_lines(el, el.state() if st is None else st, u["cells"]) if u["form"] == "type" else {}
    hint = "".join(f"{r} is, by its figures, the mean of {x['members'][0]}..{x['members'][-1]} (in {x['matches']} of {x['comparable']} "
                   f"columns): if its words say so, that is its role (dig-a role "
                   f"{el.ref}/{r} --as mean --of LINES, the lines the print says it is taken over), and its type is then not asked; "
                   for r, x in sorted(means.items()))
    return hint + (f"a note of this table that says what it means is an entry for the table (dig-a legend {el.ref.slug} --add --mark "
            f"\"{m}\" --form {u['form']} --words \"…\" --kind K --at SLUG/pN/ELEMENT/ROW --scope {el.ref}); what the book says once "
            f"(its explanatory notes, a key of signs: dig-a legend {el.ref.slug} --propose lists the lines that read so), or that "
            f"nothing in it or its series explains it (dig-a legend {el.ref.slug} --nowhere --mark \"{m}\" --form {u['form']} "
            f"--looked \"…\"), is the book's legend, made by its plan or its step: say in the report what you found; a mark printed "
            f"here that nothing on these pages nor in the book's notes explains, recorded for this page (dig-a legend {el.ref.slug} "
            f"--nowhere --mark \"{m}\" --form {u['form']} --scope {el.ref.page} --looked \"…\"), waits for the book's step")


def type_entries(el, ents: list[Entry] | None = None) -> list[Entry]:
    if is_notes(el) or is_head(el):
        return []
    return [e for e in in_force(el, ents).values() if e.mark.form == "type" and not e.nowhere()]


def type_readings(el) -> list[dict]:
    out = []
    for p in sorted((el.dir / "readings").glob("*.json")):
        r = lib.read_json(p)
        if r and r.get("kind", "table") == "table" and (r.get("method") or {}).get("markup"):
            out.append(r)
    return out


def type_parts(el, st: dict, ents: list[Entry] | None = None) -> list[dict]:
    from . import numfmt
    from .element import match_cols, match_rows
    want = {e.mark.text: e for e in type_entries(el, ents)}
    if not want or st.get("kind") != "table":
        return []
    fmt = numfmt.of(el.ref.slug, el.ref)
    figcols = _figure_columns(st, fmt)
    marked = st.get("marked") or {}
    votes: dict = {}
    for rd in type_readings(el):
        try:
            rm, cm = match_rows(st, rd, fmt), match_cols(st, rd)
        except Exception:          # noqa: BLE001
            continue
        theirs = {r["id"]: r for r in rd["rows"]}
        for r, orow in rm.items():
            for c, oc in cm.items():
                if c in figcols and role_of(st, r) not in TYPE_ROLES and re.search(r"\d", str(st["rows"][r].get(c) or "")):
                    votes.setdefault((r, c), {})[rd["id"]] = type_of((theirs[orow].get("marked") or {}).get(oc))
    out = []
    for (r, c), vs in sorted(votes.items()):
        now = type_of(marked.get((r, c)))
        if any(t is not None and t != now for t in vs.values()):
            out.append({"row": r, "col": c, "stored": now, "readings": vs, "entries": sorted(e.id for e in want.values())})
    return out


def type_part_text(p: dict) -> str:
    said = "; ".join(f"{rid} reads it {t or 'plain'}" for rid, t in sorted(p["readings"].items()))
    return (f"its type is doubted: the cell is stored {p['stored'] or 'plain'}, and a reading asked to keep type sees otherwise ({said}); "
            f"the book's legend gives type a meaning here ({', '.join(p['entries'])}). Look at the print: record the type it shows "
            f"(dig-a fix REF --to FIGURE --seen \"*FIGURE*\" for italic, plain --seen for upright) or confirm it as stored")


def problems(els) -> list[str]:
    out = []
    for el in els:
        try:
            st = el.state()
            if st.get("kind") != "table":
                continue
            un = unexplained(el, st)
        except Exception:          # noqa: BLE001
            continue
        for u in un:
            out.append(f"{el.ref}: {u['n']} cells print {u['mark']} ({', '.join(u['cells'][:3])}) and the book's legend does not say "
                       f"what it means: {problems_fix(el, u, st)}")
    return out


def book_parens(slug: str) -> str | None | bool:
    hit = [e for e in entries(slug) if e.scope.level == "book" and e.mark.key() == "wrap:( )" and not e.nowhere()]
    if not hit:
        return False
    n = hit[-1].numbers
    return None if n == "none" else n


def element_parens(el) -> str | None | bool:
    ents = [e for e in entries(el.ref.slug) if e.mark.key() == "wrap:( )" and not e.nowhere() and e.scope.level in ("element", "item", "pages")]
    if not ents:
        return False
    e = in_force(el, ents).get("wrap:( )")
    if e is None:
        return False
    return None if e.numbers == "none" else e.numbers


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).casefold()
    s = re.sub(f"[{DASHES}]", "-", s)
    s = re.sub(r"[‘’‛`´]", "'", s)
    s = re.sub(r"[“”„«»]", '"', s)
    s = DOTS.sub("...", s)
    return re.sub(r"\s+", "", s)


def row_text(el, st: dict, rows: list[str]) -> str:
    out = []
    for r in rows:
        cells = st["rows"].get(r) or {}
        out.append(" ".join(str(v) for v in cells.values() if v))
    return " ".join(out)


def _rows_between(st: dict, first: str, last: str | None) -> list[str]:
    order = list(st["rows"])
    if first not in order:
        raise lib.DigaError(f"--at names row {first}, which is not a row of the element (its rows: {order[0]} … {order[-1]})" if order
                             else f"--at names row {first}, and the element holds no rows")
    if not last:
        return [first]
    if last not in order or order.index(last) < order.index(first):
        raise lib.DigaError(f"--through {last} is not a row at or after {first}")
    return order[order.index(first):order.index(last) + 1]


def cited(slug: str, at: str, through: str | None = None) -> tuple:
    from .element import Element
    from . import series
    try:
        ref = lib.Ref.parse(at)
    except lib.DigaError:
        ref = None
    if ref is None or not ref.element or not ref.row:
        raise lib.DigaError("--at is the line where the book says it, as an element row: SLUG/pN/ELEMENT/ROW (dig-a show SLUG/pN/ELEMENT "
                             "lists its rows); a place not extracted yet is extracted first, as an element of its page")
    own = lib.source(slug)["slug"]
    other = lib.source(ref.slug)["slug"]
    if other != own and other not in series.members(own):
        raise lib.DigaError(f"--at {at}: {other} is not an edition of {own}'s series (dig-a series {own}); a legend is cited from "
                             f"the book itself or another edition of it")
    el = Element(lib.Ref(other, ref.page, ref.element))
    if not el.exists():
        raise lib.DigaError(f"--at {at}: no element {el.ref} (dig-a show {other}/p{ref.page} lists the page's parts)")
    st = el.state()
    rows = _rows_between(st, ref.row, through)
    return el, st, rows, (None if other == own else other)


def words_found(words: str, text: str) -> bool:
    w = _fold(words)
    return bool(w) and w in _fold(text)


def is_notes(el, p: dict | None = None) -> bool:
    if p is None:
        from . import items
        try:
            p = items.part_of(el)
        except Exception:          # noqa: BLE001
            p = None
    return bool(p and (p.get("role") or "") in NOTE_ROLES) or el.ref.element in ("footnotes", "notes_table")


def is_head(el) -> bool:
    from . import items
    try:
        p = items.part_of(el)
    except Exception:          # noqa: BLE001
        p = None
    return el.ref.element == "head" or (p or {}).get("role") == "head"


def widest(el, slug: str) -> Scope:
    from . import items
    if el.ref.slug != lib.source(slug)["slug"]:
        return Scope("book")
    try:
        p = items.part_of(el)
    except Exception:          # noqa: BLE001
        p = None
    if not is_notes(el, p):
        return Scope("book")
    if p and p.get("item"):
        return Scope("item", item=p["item"])
    return Scope("pages", pages=(el.ref.page,))


def _pages_of_item(slug: str, item: str) -> set:
    from . import items
    return set((items.items(slug).get(item) or {}).get("pdf_pages") or [])


def within(slug: str, want: Scope, wide: Scope) -> bool:
    from .element import Element
    if wide.level == "book":
        return True
    if want.level == "book":
        return False
    if wide.level == "item":
        if want.level == "item":
            return want.item == wide.item
        if want.level in ("element", "column"):
            return wide.item in _item_chain(Element(lib.Ref.parse(want.ref)))
        return set(want.pages) <= _pages_of_item(slug, wide.item)
    allowed = set(wide.pages)
    if want.level == "pages":
        return set(want.pages) <= allowed
    if want.level in ("element", "column"):
        return lib.Ref.parse(want.ref).page in allowed
    return _pages_of_item(slug, want.item) <= allowed and bool(_pages_of_item(slug, want.item))


def parse_scope(slug: str, spec: str | None, col: str | None = None) -> Scope | None:
    if not spec:
        return None
    s = spec.strip()
    if s == "book":
        return Scope("book")
    if re.fullmatch(r"m\d+", s):
        from . import items
        if s not in items.items(slug):
            raise lib.DigaError(f"--scope {s}: no live item {s} in the map of {slug} (dig-a map {slug})")
        return Scope("item", item=s)
    if re.fullmatch(r"\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*", s):
        pages = []
        for part in s.split(","):
            a, _, b = part.partition("-")
            pages += list(range(int(a), int(b or a) + 1))
        return Scope("pages", pages=tuple(sorted(set(pages))))
    try:
        ref = lib.Ref.parse(s)
    except lib.DigaError:
        ref = None
    if ref is None or not ref.element:
        raise lib.DigaError(f"--scope {spec}: book, an item (m60), pdf pages (179-181), or a table (SLUG/pN/ELEMENT, with --column COL)")
    from .element import Element
    el = Element(lib.Ref(lib.source(ref.slug)["slug"], ref.page, ref.element))
    if not el.exists():
        raise lib.DigaError(f"--scope {spec}: no element {el.ref}")
    if col:
        if col not in {c["id"] for c in el.state()["columns"]}:
            raise lib.DigaError(f"--column {col} is not a column of {el.ref}")
        return Scope("column", ref=str(el.ref), col=col)
    return Scope("element", ref=str(el.ref))


def _same_place(a: Scope, b: Scope) -> bool:
    return (a.level, a.item, tuple(a.pages), a.ref, a.col) == (b.level, b.item, tuple(b.pages), b.ref, b.col)


def add(slug: str, mark: Mark, words: str | None, kinds: list[str], at: str | None, through: str | None, scope: Scope | None,
        numbers: str | None, seen: str, by: str, looked: str | None = None, shown_by_sums: bool = False) -> dict:
    slug = lib.source(slug)["slug"]
    bad = [k for k in kinds if k not in KINDS]
    if bad:
        raise lib.DigaError(f"--kind {', '.join(bad)}: one of {', '.join(KINDS)} (other, with the book's words, when none is true)")
    if not shown_by_sums and any(k in SHOWN_KINDS for k in kinds):
        raise lib.DigaError(f"--kind {', '.join(SHOWN_KINDS)} is what the sums show (--shown); a printed line says its own kind")
    if looked is not None:
        return _add_nowhere(slug, mark, kinds, words, scope, looked, seen, by)
    if shown_by_sums:
        return _add_shown(slug, mark, kinds, words, at, scope, numbers, seen, by)
    if not at:
        raise lib.DigaError("--at is required: the line where the book says what the mark means (SLUG/pN/ELEMENT/ROW); a meaning with "
                             "no place in the book is not recorded. Nothing explains it: --nowhere --looked \"what was searched\"")
    if not words or not words.strip():
        raise lib.DigaError("--words is required: what the book says the mark means, in its own words, as printed at --at")
    if not kinds:
        raise lib.DigaError(f"--kind is required: one or more of {', '.join(KINDS)} (other when none is true: the words say it)")
    el, st, rows, edition = cited(slug, at, through)
    text = row_text(el, st, rows)
    if not words_found(words, text):
        raise lib.DigaError(f"--words {words!r} are not printed at {at}{' through ' + through if through else ''}, which reads "
                             f"{text[:200]!r}: give the book's words as that line prints them (a phrase over two lines: --through ROW)")
    wide = widest(el, slug)
    want = scope or wide
    if not within(slug, want, wide):
        raise lib.DigaError(f"--scope {want.say()} is wider than where the book says it: {at} is a note of {wide.say()}, so the entry "
                             f"holds there at most (--scope {wide.item or ','.join(map(str, wide.pages))})")
    num = numbers_of(kinds, numbers)
    for e in entries(slug):
        if e.mark.key() == mark.key() and _same_place(e.scope, want):
            raise lib.DigaError(f"{e.id} already gives {mark.say()} a meaning for {want.say()}: {e.words!r} ({e.at}); "
                                 f"drop it first (dig-a legend {slug} --drop {e.id} --reason \"…\")")
    _refuse_parens_conflict(slug, mark, want, num)
    _refuse_outside_run(slug, want)
    ev = {"event": "entry", "mark": {"form": mark.form, "text": mark.text}, "words": " ".join(words.split()), "kinds": list(kinds),
          "at": str(el.ref) + "/" + rows[0] + (f"..{rows[-1]}" if len(rows) > 1 else ""), "scope": _scope_json(want), "numbers": num,
          "edition": edition, "seen": seen or "", "by": by, "when": lib.now()}
    return _write(slug, ev)


def _add_nowhere(slug, mark, kinds, words, scope, looked, seen, by) -> dict:
    from . import printrefs
    if kinds or words:
        raise lib.DigaError("--nowhere says nothing in the book or its series explains the mark: no --kind and no --words with it")
    if not looked.strip():
        raise lib.DigaError("--nowhere needs --looked \"what was searched, where\"")
    if scope is not None and scope.level != "book":
        return _add_nowhere_here(slug, mark, scope, looked, seen, by)
    _refuse_outside_run(slug, Scope("book"))
    if printrefs.series_search(slug) is False:
        raise lib.DigaError(f"{slug} has other editions in the library and no kept search of them: dig-a find {slug} \"…\" --series "
                             f"first; a meaning one of them prints is an entry cited from it (--at EDITION/pN/ELEMENT/ROW)")
    for e in entries(slug):
        if e.mark.key() == mark.key() and e.scope.level == "book":
            raise lib.DigaError(f"{e.id} already speaks for {mark.say()} in the book; drop it first (dig-a legend {slug} --drop {e.id} "
                                 f"--reason \"…\")")
    ev = {"event": "entry", "mark": {"form": mark.form, "text": mark.text}, "words": None, "kinds": [], "at": None,
          "scope": {"level": "book"}, "numbers": "none", "looked": looked.strip(), "seen": seen or "", "by": by, "when": lib.now()}
    return _write(slug, ev)


def _add_nowhere_here(slug, mark, scope, looked, seen, by) -> dict:
    if scope.level == "column":
        raise lib.DigaError("--nowhere --scope: the pages (or the table, or the item) whose print was searched, not one column")
    for e in entries(slug):
        if e.mark.key() != mark.key():
            continue
        if _same_place(e.scope, scope):
            raise lib.DigaError(f"{e.id} already speaks for {mark.say()} in {scope.say()}; drop it first (dig-a legend {slug} --drop {e.id} "
                                 f"--reason \"…\")")
        if not e.nowhere() and within(slug, scope, e.scope):
            raise lib.DigaError(f"{e.id} gives {mark.say()} the meaning the book prints for {e.scope.say()} ({e.words!r}, {e.at}): that "
                                 f"explains it in {scope.say()}")
    ev = {"event": "entry", "mark": {"form": mark.form, "text": mark.text}, "words": None, "kinds": [], "at": None,
          "scope": _scope_json(scope), "numbers": "none", "looked": looked.strip(), "seen": seen or "", "by": by, "when": lib.now()}
    return _write(slug, ev)


def waiting(slug: str) -> list[Entry]:
    ents = entries(slug)
    book = {e.mark.key() for e in ents if e.scope.level == "book"}
    return [e for e in ents if e.nowhere() and e.scope.level != "book" and e.mark.key() not in book]


def _add_shown(slug, mark, kinds, words, at, scope, numbers, seen, by) -> dict:
    from . import shown
    if words or at:
        raise lib.DigaError("--shown records a meaning no line prints, shown by the book's sums: no --words and no --at (a line that "
                             "prints it is an entry with --at, never an inference)")
    if any(k not in SHOWN_KINDS for k in kinds):
        raise lib.DigaError(f"--shown records only what the sums show, under its own kind ({', '.join(SHOWN_KINDS)}): the sums cannot tell "
                             f"none from not available or not applicable, so {', '.join(k for k in kinds if k not in SHOWN_KINDS)} needs "
                             f"the line that prints it (--add --at) or a look; give no --kind")
    kinds = list(SHOWN_KINDS)
    if mark.form not in shown.READINGS:
        raise lib.DigaError(f"--form {mark.form}: the sums read marks of the forms {', '.join(shown.READINGS)}")
    want = scope or Scope("book")
    _refuse_outside_run(slug, want)
    for e in entries(slug):
        if e.mark.key() != mark.key():
            continue
        if _same_place(e.scope, want):
            raise lib.DigaError(f"{e.id} already speaks for {mark.say()} in {want.say()}: {describe(e)}; drop it first (dig-a legend {slug} "
                                 f"--drop {e.id} --reason \"…\")")
        if not e.nowhere() and not e.shown() and within(slug, want, e.scope):
            raise lib.DigaError(f"{e.id} gives {mark.say()} the meaning the book prints for {e.scope.say()} ({e.words!r}, {e.at}): what "
                                 f"the sums show does not overrule the print")
    ev = shown.measure(slug, mark, want)
    best, why = shown.winner(ev)
    if best is None:
        raise lib.DigaError(f"the sums do not show what {mark.say()} means in {want.say()}: {why}. Measured: {shown.say(ev)}. Find the line "
                             f"that prints it (an entry with --at), or record that nothing explains it (--nowhere)")
    if best == "above":
        raise lib.DigaError(f"the sums show {mark.say()} standing for the figure above it ({shown.say(ev)}): a repeat mark, not a legend "
                             f"entry (dig-a repeat {slug} …)")
    if best != "none":
        raise lib.DigaError(f"the sums show {mark.say()} {shown.SAY[best]} ({shown.say(ev)}): a shown entry records only a mark that adds "
                             f"nothing in the sums; what a counted or negated figure means only a printed line gives")
    num = "none"
    _refuse_parens_conflict(slug, mark, want, num)
    out = {"event": "entry", "basis": "shown", "mark": {"form": mark.form, "text": mark.text}, "words": None, "kinds": list(kinds),
           "at": None, "scope": _scope_json(want), "numbers": num, "evidence": {**ev, "chosen": best}, "seen": seen or "", "by": by,
           "when": lib.now()}
    return _write(slug, out)


def remeasure(slug: str, eid: str, by: str) -> dict:
    from . import shown
    slug = lib.source(slug)["slug"]
    e = {x.id: x for x in entries(slug)}.get(eid)
    if e is None or not e.shown():
        raise lib.DigaError(f"{eid}: no entry inferred from the sums in {slug}'s legend (dig-a legend {slug} lists them)")
    ev = shown.measure(slug, e.mark, e.scope)
    best, why = shown.winner(ev)
    out = lib.append_jsonl(path(slug), lambda ex: {"event": "measure", "id": eid, "evidence": {**ev, "chosen": best}, "why": why, "by": by,
                                                    "when": lib.now()})
    _CACHE.clear()
    return out


def _scope_json(s: Scope) -> dict:
    return {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(s).items() if v not in (None, ())}


def _refuse_parens_conflict(slug: str, mark: Mark, want: Scope, num: str) -> None:
    if mark.key() != "wrap:( )" or want.level != "book":
        return
    declared = (lib.source(slug).get("numbers") or {}).get("parens")
    mine = None if num == "none" else num
    if declared and declared != mine:
        raise lib.DigaError(f"source.json numbers.parens says '{declared}' and this entry reads a figure in parentheses as "
                             f"'{num}': the legend is the one place that says it. Declare the numbers again without \"parens\" "
                             f"(dig-a numbers {slug} --set '{{…}}' --basis \"…\"), then add the entry")


def _refuse_outside_run(slug: str, want: Scope) -> None:
    from . import runner
    run, _ = runner.active_run()
    if not run or run.get("kind") not in ("unit", "refresh", "comments"):
        return
    if want.level == "book":
        raise lib.DigaError(f"a book's legend is said by its plan or its step, what a mark means and that nothing explains it alike: "
                             f"a {run['kind']} run gives a mark a meaning only for its pages' tables, citing the line that prints it "
                             f"(--scope ITEM, PAGES or SLUG/pN/ELEMENT); a mark its pages print and nothing on them or in the book's "
                             f"notes explains is recorded for those pages: dig-a legend {slug} --nowhere --mark M --form F --scope PAGES "
                             f"--looked \"what was searched\" (the book's step says it for the book); say in the report what the book's "
                             f"legend needs")


def _write(slug: str, ev: dict) -> dict:
    def make(existing):
        n = sum(1 for e in existing if e.get("event") == "entry") + 1
        return {**ev, "id": f"G{n:03d}"}
    out = lib.append_jsonl(path(slug), make)
    _CACHE.clear()
    return out


def drop(slug: str, eid: str, reason: str, by: str) -> dict:
    slug = lib.source(slug)["slug"]
    have = {e.id: e for e in entries(slug)}
    if eid not in have:
        raise lib.DigaError(f"no entry {eid} in force in {slug}'s legend (dig-a legend {slug} lists them)")
    if not reason or not reason.strip():
        raise lib.DigaError("--drop needs --reason \"why the entry does not hold\"")
    _refuse_outside_run(slug, have[eid].scope)
    out = lib.append_jsonl(path(slug), lambda ex: {"event": "drop", "id": eid, "reason": reason.strip(), "by": by, "when": lib.now()})
    _CACHE.clear()
    return out


def describe(e: Entry) -> str:
    if e.nowhere() and e.scope.level != "book":
        return (f"{e.id} {e.mark.say()}: explained nowhere on {e.scope.say()} ({e.looked}) [{e.scope.say()}; what it means in the book, "
                f"or that nothing explains it, is the book's step's to say]")
    if e.nowhere():
        return f"{e.id} {e.mark.say()}: explained nowhere ({e.looked}) [{e.scope.say()}]"
    if e.shown():
        return (f"{e.id} {e.mark.say()}: = {', '.join(e.kinds)} (sums read it as {e.numbers}) [{e.scope.say()}; {inferred(e)}]"
                + ("" if e.holds else " (out of force)"))
    src = f"{e.at}" + (f", from the edition {e.edition}" if e.edition else "")
    return f"{e.id} {e.mark.say()}: {e.words!r} = {', '.join(e.kinds)} (sums read it as {e.numbers}) [{e.scope.say()}; {src}]"


SYMBOL_LINE = re.compile(r"^\s*(\(\s*\)|\[\s*\]|(?:\.\s*){2,}|…|[-–—−]+|[^\w\s()\[\].,;:]{1,3}|[^\W\d_]{1,2}\s*=)\s+(\S.{2,})$")


def propose(slug: str) -> list[dict]:
    from . import printrefs
    from .element import all_elements
    slug = lib.source(slug)["slug"]
    out = []
    have = {e.mark.key() for e in entries(slug) if e.scope.level == "book"}
    for el in all_elements(slug):
        try:
            st = el.state()
        except Exception:          # noqa: BLE001
            continue
        rows = list(st["rows"].items())
        if st.get("kind") == "table" and len(st["columns"]) >= 2 and len(rows) <= 60:
            for rid, cells in rows:
                vals = [str(v).strip() for v in cells.values()]
                first, rest = (vals[0] if vals else ""), " ".join(v for v in vals[1:] if v)
                if first and rest and not re.search(r"\d", first) and not LETTER.search(first) and len(first) <= 4:
                    out.append({"at": f"{el.ref}/{rid}", "mark": first, "words": rest[:160], "from": "a table of marks"})
        else:
            for rid, cells in rows:
                t = " ".join(str(v) for v in cells.values() if v)
                m = SYMBOL_LINE.match(t)
                if m and len(t) < 160:
                    out.append({"at": f"{el.ref}/{rid}", "mark": m.group(1).rstrip("= ").strip(), "words": m.group(2).strip(),
                                "from": "a line that opens with a mark"})
    try:
        keys = printrefs.book_keys(slug)
    except Exception:          # noqa: BLE001
        keys = {}
    for mark, r in sorted(keys.items()):
        t = r.get("target") or {}
        out.append({"at": t.get("ref") + (f"/{t['row']}" if t.get("row") else "") if t.get("type") == "element" else None,
                    "mark": mark, "words": None, "from": f"a key record at {r.get('at_ref')}: {str(r.get('why') or '')[:140]}",
                    "nowhere": t.get("type") == "none"})
    for x in out:
        try:
            x["key"] = mark_of(x["mark"]).key() if x["mark"] not in ("italic", "bold") else f"type:{x['mark']}"
        except lib.DigaError:
            x["key"] = None
        x["recorded"] = x["key"] in have
    return out


def propose_sums(slug: str) -> list[dict]:
    from . import shown
    from .element import all_elements
    slug = lib.source(slug)["slug"]
    ents = entries(slug)
    said = {e.mark.key(): e for e in ents if e.scope.level == "book"}
    els = []
    marks: dict = {}
    for el in all_elements(slug):
        try:
            st = el.state()
        except Exception:          # noqa: BLE001
            continue
        if st.get("kind") != "table":
            continue
        els.append(el)
        for k, x in used(el, st).items():
            marks.setdefault(k, x["mark"])
    out = []
    for k, m in sorted(marks.items()):
        e = said.get(k)
        if (e is not None and not e.nowhere()) or m.form not in shown.READINGS:
            continue
        ev = shown.measure(slug, m, Scope("book"), ents, els)
        best, why = shown.winner(ev)
        note = {"above": " (a repeat mark, not a legend entry)", "value": " (counted as itself: says nothing of what the mark means)"}
        out.append({"mark": m.say(), "form": m.form, "entry": e.id if e else None, "said": shown.say(ev),
                    "shows": (shown.SAY[best] + note.get(best, "")) if best else None, "why": why})
    return out


def number_of(text, ms: list[Meaning], by_id: dict, fmt):
    from . import numfmt
    for m in ms:
        e = by_id.get(m.entry)
        if e is not None and m.form == "wrap" and e.numbers in ("value", "negative"):
            n = numfmt.value(str(text or ""), fmt)
            if n is not None:
                return n
    return None


def say_number(n) -> str:
    if isinstance(n, float) and n.is_integer():
        n = int(n)
    return str(n)


def say_marks(ms: list[Meaning]) -> str:
    return " + ".join(f"{m.mark} {'/'.join(m.kinds) if m.kinds else 'explained nowhere'}{' inferred from sums' if m.basis == 'shown' else ''} "
                      f"({m.entry})" for m in ms)


def for_export(el, st: dict, fmt) -> dict | None:
    ents = entries(el.ref.slug)
    if not ents:
        return None
    force = in_force(el, ents)
    ms = meanings(el, st, ents)
    if not ms and not force:
        return None
    by_id = {e.id: e for e in ents}
    numbers = {}
    for k, v in ms.items():
        n = number_of(st["rows"][k[0]].get(k[1]), v, by_id, fmt)
        if n is not None:
            numbers[k] = n
    return {"meanings": ms, "numbers": numbers, "in_force": list(force.values()), "by_id": by_id}
