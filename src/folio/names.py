"""Element names (R46): what a reader calls an element, beside folio's id (t57c, imp, left). `printed`: the table number and
title as the page prints them (may be shortened, the number kept); `ours`: a short description in the agent's words.
`backfill` derives names for elements made before names were asked for, by deterministic rules, and leaves the rest."""
from __future__ import annotations

import re

from . import lib

SOURCES = ("printed", "ours")
MAX = 64


def check(name: str, src: str) -> str:
    name = " ".join(str(name or "").split())
    if src not in SOURCES:
        raise lib.FolioError(f"a name's source is {' or '.join(SOURCES)}")
    if not name:
        raise lib.FolioError("a name needs some words")
    if len(name) > MAX:
        raise lib.FolioError(f"a name is at most {MAX} characters ({len(name)}): keep the printed number and shorten the title "
                             f"(docs/names.md), e.g. 'Table 57C · Pupils by school type'")
    if re.fullmatch(r"[a-z]+\d*[a-z]?(_[a-z0-9]+)*", name):
        raise lib.FolioError(f"'{name}' looks like an id: a name is what a reader of the book calls it (docs/names.md)")
    return name


# ---- backfill -----------------------------------------------------------------------------------------------------------

ROLE = [   # (id pattern, plain name): page parts every book has
    (r"head\w*", "Page heading"),
    (r"hd\d*", "Column heads"),
    (r"(footnotes?|fn\d*|foot\w*)", None),           # "Footnotes (1)–(8)", from the marks
    (r"(contents?|toc)\d*", "Contents"),
    (r"reg(ister)?\d*", "Register"),
    (r"notes?\d*", "Notes"),
    (r"margin\w*", "Margin notes"),
    (r"plate\d*", "Plate"),
    (r"text", "Page text"),
    (r"cl", "Text, left column"),
    (r"cr", "Text, right column"),
    (r"cw\d*", "Text, full width"),
]
_MARK = re.compile(r"^\s*(\(\s*(\d{1,2}|[a-z*†‡§])\s*\)|(\d{1,2}|[a-z*†‡§])\))")
_CAPTION = re.compile(r"^\s*(TABLE|TABLEAU|TABEL|TABLA)\s+(?:N[o°]\.?\s*)?(\d+\s?[A-Z]?)\b\.?\s*(\((?:fin|suite|continued|concluded|vervolg|end)\))?\.?"
                      r"\s*(?:[-–—:]+\s*(.*))?$", re.I)
_DIRECTION = re.compile(r"^(IMPORTATIONS|EXPORTATIONS)\b[^/]*?(?=\(|$)")
_ITEM = re.compile(r"^\s*(\d{2,4}(?:\s?(?:bis|ter|quater|[A-Z]))?)\s*\.\s*[—–-]")


def _lines(st: dict) -> list[str]:
    """The text of each row: the 'text' column of key/text rows, else the cells joined."""
    out = []
    for cells in st["rows"].values():
        if "text" in cells and len(cells) <= 3:
            out.append(str(cells.get("text") or ""))
        else:
            out.append(" | ".join(str(v) for v in cells.values() if v))
    return out


def _calm(s: str) -> str:
    """'MAIZE. — AREA *), PRODUCTION' -> 'Maize — area, production': capitals lowered, marks and stray dots dropped."""
    s = s.split(" | ")[0]                                     # a bilingual caption line: the first language
    s = re.sub(r"^(table|tableau|tabel)\s+\d+\s?[a-z]?\.?\s*[-–—:]*\s*", "", s, flags=re.I)       # the number said again
    s = re.sub(r"\s*\([^)]*\b(t\d+\w*|pdf|see|cf)\b[^)]*\)", "", s)                     # a note folio's map added, not printed
    s = re.sub(r"\s*\*+\)?|\s*\(\d\)|\s+\d\)", "", s)
    s = re.sub(r"\.\s*—", " —", s).strip(" .;:")
    words = s.split()
    if words and sum(w.isupper() for w in words if len(w) > 1) >= max(1, len([w for w in words if len(w) > 1]) // 2):
        s = s.lower()
    s = re.sub(r"\s+", " ", s)
    return s[:1].upper() + s[1:]


def _proper(s: str) -> str:
    """'TRIPOLITAINE ET CYRÉNAÏQUE' -> 'Tripolitaine et Cyrénaïque' (a place name: each word capitalised, French small words kept small)."""
    small = {"de", "des", "du", "et", "la", "le", "les", "en", "au", "aux", "d'", "l'", "sur"}
    out = []
    for i, w in enumerate(s.strip(" .").lower().split()):
        w = re.sub(r"^(d'|l')(\w)", lambda m: m.group(1) + m.group(2).upper(), w)
        out.append(w if (i and w in small) or w[:2] in ("d'", "l'") else w[:1].upper() + w[1:])
    return " ".join(out)


def _cut(s: str, n: int = 60) -> str:
    s = " ".join(s.split())
    if len(s) <= n:
        return s
    cut = s[:n - 1].rsplit(" ", 1)[0].rstrip(" ,;:—-·")
    return cut + "…"


def _footnotes(st: dict) -> str:
    marks = []
    for cells in st["rows"].values():
        k = str(cells.get("key") or "").strip() or next((str(v) for v in cells.values() if v), "")
        m = _MARK.match(k)
        if m:
            marks.append(m.group(1).replace(" ", ""))
    if not marks:
        return "Footnotes"
    return f"Footnote {marks[0]}" if len(marks) == 1 or marks[0] == marks[-1] else f"Footnotes {marks[0]}–{marks[-1]}"


def role_name(element: str, st: dict) -> str | None:
    for rx, name in ROLE:
        if re.fullmatch(rx, element, re.I):
            return name or _footnotes(st)
    return None


def _captions(lines: list[str]) -> list[dict]:
    """Table captions in a page's heading: [{word, num, cont, title}] (title from the caption, else the next line)."""
    out = []
    for i, ln in enumerate(lines):
        m = _CAPTION.match(ln.split(" | ")[-1] if " | " in ln and not _CAPTION.match(ln) else ln)
        if not m:
            continue
        title = m.group(4) or ""
        if not title:
            for nxt in lines[i + 1:i + 3]:
                t = nxt.split(" | ")[-1].strip()
                if t and not re.fullmatch(r"[\W\d]+|pays|page.*|countries|continent.*", t, re.I) and not _CAPTION.match(t):
                    title = t
                    break
        out.append({"word": m.group(1).capitalize(), "num": m.group(2).replace(" ", "").upper(), "cont": m.group(3) or "", "title": title})
    return out


def _caption_name(c: dict, word: str | None = None) -> str:
    head = f"{word or c['word']} {c['num']}" + (f" {c['cont']}" if c["cont"] else "")
    return _cut(f"{head} · {_calm(c['title'])}" if c["title"] else head)


def _id_number(element: str):
    m = re.match(r"^t(\d+)([a-z]?)(?:$|[-_])", element, re.I)
    return (m.group(1), m.group(2).upper()) if m else (None, None)


def _norm_label(s: str) -> str:
    return re.sub(r"[\s.]", "", str(s or "")).upper()


def page_names(slug: str, page: int, els: list, mp: list, state: dict) -> dict:
    """{element: (name, src, rule)} for the elements of one page that a rule names with certainty; ambiguous ones are left out.
    `state` carries what runs over pages (the FR country of a continued imp/exp table)."""
    out = {}
    sts = {e.ref.element: e.state() for e in els}
    head = next((sts[e] for e in sorted(sts) if e.lower().startswith("head") and sts[e]["rows"]), None)
    hlines = _lines(head) if head else []
    tables = [e for e in sts if sts[e]["kind"] == "table" and role_name(e, sts[e]) is None]
    for e, st in sts.items():
        r = role_name(e, st)
        if r:
            out[e] = (r, "ours", "role")
    caps = _captions(hlines)
    if head and {"key", "text"} <= {c["id"] for c in head["columns"]}:      # a heading typed as key | text rows (Indisch)
        kv = {}
        for cells in head["rows"].values():
            kv.setdefault(str(cells.get("key") or "").strip().lower().replace("_", " "), str(cells.get("text") or "").strip())
        num = re.sub(r"^(table|tabel)\s*", "", kv.get("table number") or kv.get("table") or "", flags=re.I).strip(" .")
        title = kv.get("title en") or kv.get("title") or kv.get("title nl") or ""
        if re.fullmatch(r"\d+\s?[A-Za-z]?", num) and title:
            caps.append({"word": "Table", "num": num.replace(" ", "").upper(), "cont": "", "title": title})
    entries = [m for m in mp if m.get("label") and page in (m.get("pdf_pages") or []) and m.get("kind") in ("table", "entry", "section")]
    ids = [_id_number(t) for t in tables]
    nums_here = [n for n, _ in ids if n]
    for e in tables:
        num, suf = _id_number(e)
        # the map: a table number recorded with its title for this page
        if num and nums_here.count(num) == 1 or (num and suf and ids.count((num, suf)) == 1):     # its number is in no other id here
            exact = [m for m in entries if _norm_label(m["label"]) == num + suf]
            if len(exact) == 1:
                out[e] = (_cut(f"Table {exact[0]['label'].strip(' .')} · {_calm(exact[0]['title'])}"), "printed", "map")
                continue
            if not suf:
                byc = [c for c in caps if c["num"] == num]
                if byc:
                    out[e] = (_caption_name(byc[0]), "printed", "caption")
                    continue
        # the page heading: one table on the page, one table number in its caption(s)
        nums = {c["num"] for c in caps}
        if len(tables) == 1 and len(nums) == 1:
            out[e] = (_caption_name(caps[0]), "printed", "caption")
            continue
        if len(tables) == 1 and not caps and len(entries) == 1 and entries[0].get("kind") == "table":
            out[e] = (_cut(f"Table {entries[0]['label'].strip(' .')} · {_calm(entries[0]['title'])}"), "printed", "map")
            continue
        # French Tableau général: imp/exp (a country's goods) and left/right (two columns of goods by country)
        low = e.lower()
        pieces = [re.sub(r"\s*\([^)]*\)\s*$", "", p).strip() for ln in hlines[:3] for p in ln.split(" / ")]
        notes = [(re.sub(r"\s*\([^)]*\)\s*$", "", p).strip(), (re.search(r"\(([^)]*)\)\s*$", p) or [None, ""])[1]) for ln in hlines[:3] for p in ln.split(" / ")]
        if re.match(r"^(imp|exp)", low):
            word = "IMPORTATIONS" if low.startswith("imp") else "EXPORTATIONS"
            if not any(p.upper().startswith(word) for p in pieces):
                continue
            first = next(iter(st["rows"].values()), {}) if (st := sts[e])["rows"] else {}
            lab = str(first.get(st["columns"][0]["id"]) or "") if first else ""
            rest = [v for k, v in first.items() if k != st["columns"][0]["id"] and str(v).strip()] if first else []
            key = (slug, low[:3])
            if lab and not rest and sum(ch.isupper() for ch in lab) >= 0.7 * sum(ch.isalpha() for ch in lab) and len(lab) > 3:
                country = _proper(lab)
                state[key] = country
                out[e] = (_cut(f"{_calm(word)} · {country}"), "printed", "fr-country")
            elif state.get(key) and state.get(key + ("page",)) == page - 1:
                out[e] = (_cut(f"{_calm(word)} · {state[key]} (cont.)"), "printed", "fr-country")
            state[key + ("page",)] = page
            continue
        if low in ("left", "right"):
            direction = next((p for p in pieces if re.match(r"^(IMPORTATIONS|EXPORTATIONS)", p)), None)
            secs = [(p, n) for p, n in notes if p and p.isupper() and not re.match(r"^(IMPORTATIONS|EXPORTATIONS)", p) and "|" not in p
                    and not re.fullmatch(r"[\d\W]+", p) and ("running head" in n or n in ("left", "right", "left and right"))]
            side = [p for p, n in secs if low in n or "left and right" in n or ("running head" in n and "left" not in n and "right" not in n)]
            if not direction or len(set(side)) > 1:
                continue
            st = sts[e]
            items = [m.group(1) for cells in st["rows"].values() for v in list(cells.values())[:2] if (m := _ITEM.match(str(v or "")))]
            items = list(dict.fromkeys(items))
            tail = f"nos {items[0]}–{items[-1]}" if len(items) > 1 else f"no {items[0]}" if items else f"{low} half"
            if not side and not items:       # no section heading over this half and no item number in it: nothing printed to name it by
                continue
            d = re.match(r"^(IMPORTATIONS|EXPORTATIONS)", direction).group(1)
            out[e] = (_cut(f"{_calm(d)} · {_calm(side[0])} · {tail}" if side else f"{_calm(d)} · {tail}"), "printed", "fr-goods")
    # two elements of a page with one name tell a reader nothing: neither is named by a rule
    seen: dict = {}
    for e, (n, _, _) in out.items():
        seen.setdefault(n, []).append(e)
    for n, es in seen.items():
        if len(es) > 1 and not all(out[x][2] == "role" for x in es):
            for x in es:
                out.pop(x, None)
    return out


def coverage(slugs: list[str]) -> dict:
    """Per book: live elements, named (printed, ours)."""
    from .element import all_elements
    out = {}
    for slug in slugs:
        c = {"elements": 0, "printed": 0, "ours": 0}
        for e in all_elements(slug):
            st = e.state()
            if not st["base"]:
                continue
            c["elements"] += 1
            if st.get("name"):
                c[st["name_src"]] += 1
        out[slug] = c
    return out


def unnamed(slug: str, pages=None) -> list:
    from .element import all_elements
    return [e for e in all_elements(slug, pages=pages) if (st := e.state())["base"] and not st.get("name")]
