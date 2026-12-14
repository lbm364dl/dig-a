from __future__ import annotations

import os
import re

from . import lib, numfmt

CHECKLIST = 40
SKIP_EL = ("head", "footnotes", "marks", "text", "contents")
KINDS = ("handin", "structure", "build", "roles", "pins", "names", "items", "reasons", "ocr", "sums", "figures", "slips", "typed", "braces", "gathers", "once", "groups", "legend", "left", "settle", "same", "print", "gap", "glyphs", "keys", "cites", "coverage", "pictures", "placement", "refs", "held", "waits", "facts", "comments", "misfit", "lesson")
KIND_WHY = {
    "handin": ("hand-in refuses this on the unit as it stands now, with the same check `harness done --refresh` runs: a rule or a book's "
               "check changed since the unit was accepted (a claim that no longer holds, a check that now fails), and the line says what "
               "settles it (R64)"),
    "structure": "the extraction must be faithful to the print: without the printed header the columns cannot be read as printed (R1)",
    "build": "a page is shown as a reader takes it in: its parts in reading order, nested as the page nests them (R72, R74)",
    "roles": "a line printed across the table (a year, a heading) stored as a first-column value reads as data with empty cells (c006)",
    "pins": "every printed figure is traced to its place on the page; boxes made by older code may be off where pin has improved (R2, R11)",
    "names": "a reviewer reads names, not ids (R46)",
    "items": "a page opens on the things a reader names (an entry, an article, a table) and shows their parts when one is picked (R61)",
    "reasons": "why a digit is held, a doubt open or a misprint kept is a code from the closed list, so it can be counted and shown (R45)",
    "ocr": "a figure the OCR reads otherwise, a doubt raised because two readings differ and a sum nothing explains are places an agent looks at first, with the readers on a close crop and the sums, never a person's question by themselves: a person sees what an agent looked at and could not settle (R41, R124; tabgencom: 55 of a reviewer's 325 answers came from the OCR's list alone)",
    "sums": "a sum doubt reaches the reviewer only after dig-a and the agent tried to explain it (R50, comments c007, c008)",
    "figures": "a cell of a column of figures that is not a figure ('78!') states no number: every sum counts it as nothing, and the reader put a stray character for a digit it did not make out (anuario-es-1943 pdf 65)",
    "slips": "a run of figures the reader put a line or more off their labels gives every figure of it to the wrong line; dig-a finds it on the page and says what shows it, and it is fixed by moving the reader's figures back or reading in bands, never by typing the table (R115)",
    "typed": "a figure an agent typed where the vision model read another is a correction of the model's reading with no word of what is printed: the readers read it on a crop first, and the agent's eye only where they still disagree, saying what it saw (R111; tabgencom p62 Embarcations typed 1.734, read 1.731)",
    "braces": "a brace that groups lines under a label gives each line that label: a brace kept as a character, or a line left without the label beside its brace, reads wrong in every use of the table (R127, tabgencom-fr-1928-p1 c018)",
    "gathers": "a label printed inside a column beside the lines its brace encloses (TOTAUX { Quantités / Valeurs in the countries column, "
               "GIROFLE { Clous / Griffes in the goods column) is recorded where it is printed, at a level of its own, never moved into a "
               "neighbouring column or out to a margin it does not stand in: otherwise the table reads a total as a good of its own and two "
               "goods of one column stand in different places",
    "once": "a figure printed once for several lines (a block's mean at the point of the brace over its countries, set between two "
            "lines; one mean for three goods; a decade mean braced over several blocks) is held for those lines where it is stored: "
            "otherwise every use of the table reads it as the figure of the one line it happens to sit on (tdc-fr-1867-1876-p1: a "
            "block's decade mean read as 'Autres pays 2,205,264' on pdf 47, in all 554 blocks of two countries or more measured "
            "2026-11-28), and a check of the block cannot find what it is the mean of",
    "groups": "a label printed once for several lines (a good's name beside the brace over its countries) applies also to the lines "
              "printed for it after them (its TOTAUX Quantités and Valeurs, its Droits perçus): the record says which lines it applies to, "
              "apart from where its brace is printed, or the export names those totals after no good and the viewer cannot show the good "
              "whole (R159, tdc-fr-1867-1876-p1 pdf 79)",
    "legend": "a mark a table prints (a figure in parentheses, dots, a dash, italic type) means what the book's own words say it means; "
              "every cell that carries it gets that meaning from the book's legend, which says where the book says it, or the mark is "
              "said once to be explained nowhere; and a mark a table's own note gives a meaning to is carried by its cells",
    "left": "a doubt the agent's own decision settles is not a question for a person: a slip read as printed is settled so, and a value a sum proves is restored with the claim dig-a checks (R82, R89)",
    "settle": "a cell whose value closes a sum no other value named for it closes is settled by arithmetic, whoever gave the value, and a held digit a sum gives is restored with that sum as its claim: neither is a question for a person, and no agent's look is needed (R131, R132; tabgencom p208/left r038 1.494 held 'last digit smudged' beside 96 + 1.494 = 1.590)",
    "same": "`same:` says one figure is printed twice; two columns of one line that are usually equal are two statistics, and a restoration resting on one of them rests on a regularity, not on the print: it is decided again with the claim that is true, or with a look (R132, judge 1725; tabgencom's general and special trade differ on 3.5% of clean lines)",
    "print": "a sum says which figure is true, not which is printed: a restoration that gives, on arithmetic alone, a digit that a reading of the cell or a look recorded on it reads otherwise at its place is decided again on the print, with a look at a crop (R132, judge 22f2; tabgencom p311/left r046 held '9?1' and restored 971 on its sum where the import, the vision model and the print show 931)",
    "glyphs": "a figure every reading agrees on, or that closes its sum, can still be a shared misread (a crossbarless 4 read as 1 in a line and in its total closes the sum on two wrong figures): where the book's own digits, a reader of another family taught by the book's closing sums, read another digit and are sure, the cell gets a look at the print; the reader is evidence and never decides (R135; tdc-fr-1867-1876-p1 pdf 42 r004/1873 held 810 and its total 10,116 where the print has 840 and 10,146)",
    "gap": "a believed sum that fails is a doubt on its total until someone explains it: a total whose block goes over parts and whose lines do not add to it, with nothing recorded, was only said by dig-a check and is raised by it now (R132; tabgencom p83-p84 exp TURQUIE, commerce spécial 20 over, its cells closed as printed and the gap recorded nowhere)",
    "keys": "a footnote key is kept as it is printed: its characters and whether it is raised; a bracket only where the page prints one",
    "cites": "an explanation that rests on a footnote, a heading or another table cites it, so the reviewer sees and is pointed at it (R52)",
    "coverage": "a footnote that defines the area a figure covers is recorded as a coverage note, so a question about the record can use it (R55)",
    "pictures": "a picture printed in the text is kept as a picture with its own id and a box that fits its ink, never as a look-alike character (R62)",
    "placement": "every cell is boxed or says why not, no box is far too small or too large for its text, and someone looked (R24)",
    "refs": "a footnote mark, 'see Table 12' or '(continued)' leads the reader to what it points at, wherever in the book it is printed (R69)",
    "held": "every printed line is held by the part that stands where it is printed; the same words printed elsewhere hold nothing (R77)",
    "waits": "print elsewhere in the book that settles a doubt is read and the doubt settled with it; a doubt left waiting on a place not read yet names it, and comes back when it is read (R110)",
    "facts": "what an agent records about a figure is data with fields the viewer draws (an equation over cells, digits held, what a crop showed), not a paragraph nobody reads (R114)",
    "comments": "the maintainer's comment is open on these pages (R19)",
    "misfit": ("a unit said the book's own check does not fit a place and was accepted with the check pending; the book's step looked "
               "at the print and found the check right there: what the record holds at that place is not what the print shows, and "
               "the unit is held to the check again"),
    "lesson": "a comment after this unit was accepted taught something dig-a cannot decide here",
}
LESSON_RX = [
    ("structure", r"structure|header|faithful|year lines?|first[- ]column|\brow roles?|\broles?\b|\bspans?\b|spanning|heading|layout pieces"),
    ("roles", r"year lines?|first[- ]column|spanning the whole row|single cell spanning|label[- ]only|heading"),
    ("pins", r"\bbox(es)?\b|bounding|\bpin(s|ned)?\b|layout|word ocr|not fetched|cells, etc|no ocr box"),
    ("ocr", r"ocr\b.{0,60}(read|disagree|mismatch|differ)|disagree|mismatch|differ(s|ent)? (from|between)"),
    ("sums", r"\bsums?\b|computed|\btotals?\b.{0,40}(differ|off|wrong|huge)|starts with a \d and not an? \d|misread digit"),
    ("typed", r"typed (by|from)|typed it|retyp|why (did|is) (it|this) (a|an)? ?\d|agent decided"),
    ("figures", r"not a figure|stray (character|mark)|['\"]\d+!|\d!\d"),
    ("names", r"\bnames?\b|\bcaption"),
    ("items", r"\bhierarch|top[- ]level|right[- ](hand )?(menu|panel)"),
    ("reasons", r"\breason codes?|why (a|the) (digit|doubt|figure) (is|was) held"),
    ("cites", r"foot\s*-?notes?|\bexplanations?\b.{0,60}(connect|link|cite)|unknown sex"),
    ("refs", r"foot\s*-?notes?.{0,60}(not found|missing|other page|elsewhere|end of (the )?table)|\bnot found\b.{0,30}foot|\bsee (table|page|notes)|\bcontinued\b"),
    ("waits", r"(another|other) part of the book|rest of the book|elsewhere in the book|(read|reading) (that|another|the other) (part|table)"),
    ("coverage", r"\bcoverage notes?|includes?\b.{0,40}(territor|area)|frontiers? of|which area|polygon"),
]
LEGACY = re.compile(r"legacy|run before|before the changes|new system|older|predate|did this not go through", re.I)

CUT = re.compile(r"… and (\d+) more\b")


def few(xs, n: int = 8, sep: str = ", ") -> str:
    xs = [str(x) for x in xs]
    return sep.join(xs[:n]) + (f" … and {len(xs) - n} more" if len(xs) > n else "")


def every_line(it: dict) -> list[str]:
    cut = CUT.search(f"{it.get('where', '')} {it.get('what', '')}")
    return list(it.get("every") or []) if cut or it.get("show_every") or it.get("clipped") else []


ITEM_SINCE = {k: 1 for k in ("structure", "roles", "pins", "names", "reasons", "ocr", "sums", "comments", "lesson")} | {"cites": 2, "ocr": 24, "left": 15, "sums": 15, "pins": 39, "coverage": 4, "items": 5, "pictures": 5, "placement": 12, "refs": 16, "roles": 40, "build": 18, "held": 38, "structure": 29, "figures": 19, "waits": 20, "facts": 21, "slips": 22, "typed": 23, "braces": 25, "gathers": 32, "once": 33, "groups": 37, "misfit": 34, "handin": 35, "legend": 30, "keys": 31, "settle": 26, "same": 26, "print": 27, "gap": 27, "glyphs": 28}


TEXT_AS_PRINTED = "2026-11-17a"
_MATH = re.compile(r"\$\$.*?\$\$|\$[^$]*\$", re.S)
# print-fact: a dash in running text stands after a colon or stop, or between spaces inside a sentence
_DASH_AS_HYPHEN = re.compile(r"[:;,.]\s?-(?![-\w])|(?<=\w)\s-\s(?=\w)")


def whole_page(box) -> bool:
    return not box or (box[0] <= 5 and box[1] <= 5 and box[2] >= 995 and box[3] >= 995)


def hyphens_for_dashes(rows: list[dict], cells: dict) -> list[tuple[str, str]]:
    out = []
    for r in rows:
        if r.get("role") in ("table", "display") or r.get("part"):
            continue
        # print-fact: a minus in a formula is no dash
        t = _MATH.sub(" ", str((cells.get(r["id"]) or {}).get("text") or ""))
        for m in _DASH_AS_HYPHEN.finditer(t):
            out.append((r["id"], t[max(0, m.start() - 20):m.end() + 12].replace("\n", " ")))
    return out


def catch_up(items: str | None, because: str | None, project: bool = True, last_checklist: int | None = None) -> dict:
    ks = [k.strip() for k in (items or "").split(",") if k.strip()]
    if not ks and not (because or "").strip():
        raise lib.DigaError("say how accepted units catch up with this step: --refresh-item KIND (the item of src/diga/refresh.py that covers "
                             f"the change; kinds: {', '.join(KINDS)}), or --no-refresh-because \"…\" (e.g. a viewer-only change, nothing a unit holds)")
    bad = [k for k in ks if k not in KINDS]
    if bad:
        raise lib.DigaError(f"--refresh-item {', '.join(bad)}: not a refresh item; the kinds are {', '.join(KINDS)} (add one to refresh.py first)")
    if ks and project and last_checklist is not None and CHECKLIST <= last_checklist:
        raise lib.DigaError(f"--refresh-item {', '.join(ks)}: raise refresh.CHECKLIST (now {CHECKLIST}, as at the last project step) and set "
                             "ITEM_SINCE for the item, so every unit refreshed under the older checklist is checked for it again")
    return {"refresh_items": ks, "checklist": CHECKLIST, "no_refresh_because": (because or None) if not ks else None}


def catch_up_steps(slug: str) -> list[dict]:
    from . import harness as H
    out = []
    for e in H.project_events():
        if e.get("event") == "project_improved" and e.get("refresh_items"):
            out.append({"at": e["at"], "what": e.get("what") or "", "items": list(e["refresh_items"]), "source": "project"})
    for e in H.events(slug):
        if e.get("event") == "improved" and e.get("refresh_items"):
            out.append({"at": e["at"], "what": e.get("what") or "", "items": list(e["refresh_items"]), "source": "book"})
    return sorted(out, key=lambda x: x["at"])


def behind(c: dict, steps: list[dict]) -> list[dict]:
    since = c.get("since") or ""
    ck = (c.get("refreshed_system") or {}).get("checklist", 0) if c.get("refreshed_system") else 0
    open_kinds = set(c["counts"])
    out = []
    if c.get("refreshed_system") and ck < CHECKLIST:
        newer = sorted(k for k, v in ITEM_SINCE.items() if v > ck)
        out.append({"at": "", "what": f"checklist {ck} -> {CHECKLIST}", "items": newer, "source": "checklist", "open": [k for k in newer if k in open_kinds]})
    for st in steps:
        if st["at"] > since or any(ITEM_SINCE.get(k, 0) > ck for k in st["items"]):
            out.append({**st, "open": [k for k in st["items"] if k in open_kinds]})
    return out


def project_steps() -> list[str]:
    from . import harness as H
    out = []
    for e in H.project_events():
        if e.get("event") != "project_improved":
            continue
        t = _ts(e.get("at"))
        if out and t is not None and _ts(out[-1]) is not None and t - _ts(out[-1]) < 600:
            out[-1] = e["at"]
            continue
        out.append(e["at"])
    return out


def version_at(at: str | None, steps: list[str] | None = None) -> int:
    steps = project_steps() if steps is None else steps
    return sum(1 for s in steps if at and s <= at)


def system() -> dict:
    from . import pin
    n = len(project_steps())
    return {"step": n, "checklist": CHECKLIST, "pin_code": pin.PIN_CODE, "label": f"step {n} · checklist {CHECKLIST} · pin {pin.PIN_CODE}"}


def _ts(s):
    import datetime as dt
    try:
        return dt.datetime.fromisoformat(str(s)).timestamp()
    except (TypeError, ValueError):
        return None


def lesson_kinds(text: str) -> list[str]:
    text = re.sub(r"^\s*\[[^\]]*\]\s*", "", text or "")
    k = [kind for kind, rx in LESSON_RX if re.search(rx, text, re.I)]
    if "structure" in k and re.search(r"\bbox", text, re.I) and not re.search(r"faithful|role|span|year|layout pieces", text, re.I):
        k.remove("structure")
    if not k and LEGACY.search(text):
        k = ["structure", "pins"]
    return k


import copy
import threading

_LESSONS_LOCK = threading.Lock()
_LESSONS_CACHE: dict = {"sig": None, "val": None}


def _file_sig(p: Path) -> tuple[int, int] | None:
    try:
        st = p.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def lessons() -> list[dict]:
    from . import harness as H, viewer
    books = list(H.books())
    sig = (str(lib.home()), id(viewer.comments), id(H.complaints), id(H.comment_cause), id(H.comment_reach),
           tuple((s, _file_sig(lib.source_dir(s) / "comments.jsonl"),
                  _file_sig(H.complaints_path(s)), _file_sig(H.log_path(s))) for s in books))
    with _LESSONS_LOCK:
        if _LESSONS_CACHE["sig"] == sig and _LESSONS_CACHE["val"] is not None:
            return copy.deepcopy(_LESSONS_CACHE["val"])
    out = []
    for slug in books:
        try:
            cms = viewer.comments(slug)
        except Exception:          # noqa: BLE001
            cms = []
        cs = H.complaints(slug)
        for c in cms:
            cause = H.comment_cause(slug, c["id"]) or {}
            reach = H.comment_reach(slug, c["id"], cause)["reach"]
            ctext = " ".join(f"{cs[x]['text']} {cs[x].get('how') or ''}" for x in cause.get("complaint") or [] if x in cs)
            words = " ".join(str(c.get("text") or "").split())
            no_error = cause.get("no_error")
            kinds = lesson_kinds(words) or lesson_kinds(f"{ctext} {no_error or ''}")
            out.append({"id": f"{slug}/{c['id']}", "slug": slug, "source": "comment", "comment": c["id"], "at": c.get("at"),
                        "page": c.get("page"), "ref": c.get("ref"), "reach": reach, "words": words, "kinds": kinds,
                        "no_error": bool(no_error), "open": bool(c.get("open")), "complaints": list(cause.get("complaint") or [])})
        fixed_at = {}
        for e in lib.read_jsonl(H.complaints_path(slug)):
            if e.get("event") == "new":
                fixed_at.setdefault(e["id"], e.get("at"))
            elif e.get("event") == "fixed":
                fixed_at[e["id"]] = e.get("at")
        from_comments = {x for c in out if c["slug"] == slug for x in c.get("complaints") or []}
        for c in cs.values():
            if c["scope"] != "dig-a" or c["status"] == "rejected" or c["id"] in from_comments:
                continue
            out.append({"id": f"{slug}/{c['id']}", "slug": slug, "source": "complaint", "complaint": c["id"], "at": fixed_at.get(c["id"]),
                        "page": None, "ref": None, "reach": "project", "words": " ".join(str(c["text"]).split()),
                        "kinds": lesson_kinds(f"{c['text']} {c.get('how') or ''}"), "no_error": False, "open": c["status"] == "open",
                        "status": c["status"]})
    with _LESSONS_LOCK:
        _LESSONS_CACHE["sig"] = sig
        _LESSONS_CACHE["val"] = copy.deepcopy(out)
    return out


def reaches(lesson: dict, slug: str, pages: set, since: str | None) -> bool:
    if not lesson.get("at") or (since and lesson["at"] <= since):
        return False
    r = lesson.get("reach")
    if r == "project":
        return True
    if lesson["slug"] != slug:
        return False
    if r in ("cell", "table"):
        return lesson.get("page") in pages
    return True


def _live(el, st) -> bool:
    from . import items as I
    return bool(st.get("base")) and not st.get("retired") and not I.working(el, st)


# print-fact: a line of words only in a table of figures may be a heading printed in two languages at both ends, a units line, a section, a note or a data line in words
def label_only_rows(st: dict) -> list[str]:
    cols = [c["id"] for c in st["columns"]]
    if len(cols) < 2:
        return []
    has_digit = lambda v: any(ch.isdigit() for ch in str(v or ""))          # noqa: E731
    rows = st["rows"]
    figures = sum(1 for cells in rows.values() if any(has_digit(cells.get(c)) for c in cols[1:]))
    out = []
    for rid, cells in rows.items():
        if rid in st.get("roles", {}):
            continue
        first = (cells.get(cols[0]) or "").strip()
        rest = [str(cells.get(c) or "").strip() for c in cols[1:]]
        if first and not any(rest):
            out.append(rid)
        elif figures * 2 >= len(rows) and first and not has_digit(first) and any(rest) \
                and all(not v or (not has_digit(v) and any(ch.isalpha() for ch in v)) for v in rest):
            out.append(rid)
    return out


def no_header_said(el) -> str | None:
    why = None
    for e in el.events():
        if e["event"] == "header_none":
            why = e.get("reason") or None
    return why


def build_part(el, st) -> bool:
    from . import blocks as _B, items as _I
    return not _I.rough_layer(el, st) and not (st["kind"] == "text" and _B.is_blocks_reading(el.reading(st["base"])))


def page_build(el, st) -> bool:
    from . import blocks as _B
    rd = el.reading(st["base"]) if st["kind"] == "text" else {}
    return st["kind"] == "text" and _B.is_blocks_reading(rd) and whole_page(rd.get("box"))


def unbuilt(slug: str, pairs) -> dict:
    from . import blank as _Bl
    parts: dict = {}
    built: set = set()
    whole_texts: set = set()
    for el, st in pairs:
        try:
            if build_part(el, st):
                parts.setdefault(el.ref.page, []).append(el.ref.element)
                if st["kind"] == "text" and whole_page(el.reading(st["base"]).get("box")):
                    whole_texts.add((el.ref.page, el.ref.element))
            if page_build(el, st):
                built.add(el.ref.page)
        except (lib.DigaError, OSError, ValueError, KeyError, TypeError):
            pass
    return {pg: names for pg, names in sorted(parts.items())
            if pg not in built and not (len(names) == 1 and (pg, names[0]) in whole_texts)
            and not (_Bl.said(slug, pg) is not None and _Bl.holds(slug, pg))}


def unbuilt_pages(slug: str, pages) -> dict:
    from .element import all_elements
    pairs = []
    for el in all_elements(slug, pages=set(pages)):
        st = el.state()
        if _live(el, st):
            pairs.append((el, st))
    return unbuilt(slug, pairs)


def build_unread(names: list) -> str:
    return (f"the build of this page has not been read: it holds {len(names)} part{'s' if len(names) > 1 else ''} "
            f"({few(names, 10)}) and nothing says in what order they are read, what stands inside what, "
            "or what the page prints that none of them holds")


def build_read_command(slug: str, pg: int) -> str:
    from .element import Element
    text = Element(lib.Ref.parse(f"{slug}/p{pg}/text"))
    if text.exists():
        st = text.state()
        box = (text.reading(st["base"]).get("box") if st.get("base") else None)
        whole = "" if whole_page(box) else " --box 0 0 1000 1000"
        return f"dig-a reread {slug}/p{pg}/text --blocks{whole} --adopt \"what the build reading gives\""
    return f"dig-a read {slug}/p{pg} --as text --blocks"


def faithful_items(slug: str, pages) -> list[str]:
    from . import items as I
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=set(pages)):
        st = el.state()
        if st["rows"] and not st.get("retired") and not I.working(el, st):
            try:
                rep = I.repeats_table(el, st)
            except Exception:          # noqa: BLE001
                rep = {}
            if rep:
                tab = sorted(set(rep.values()))[0]
                out.append(f"{el.ref}: {len(rep)} lines are printed inside the table {tab} (its column heads, typed here again as text: "
                           f"{', '.join(sorted(rep))}). A table's head is recorded once, as the table's printed header (dig-a structure {tab}); "
                           f"take each of these lines out here: dig-a drop {el.ref}/ROW --seen \"where the line is printed (in the table head)\" --reason \"the table's printed head, held by {tab}\"")
        if st["kind"] != "table" or not st["rows"] or st.get("retired") or el.ref.element in SKIP_EL or I.working_copy(el.ref.element):
            continue
        if not st.get("header") and not no_header_said(el):
            out.append(f"{el.ref}: no printed header recorded: the column ids are dig-a's, the reader sees the print's own head. "
                       f"dig-a structure {el.ref} --propose > s.txt; check it against the page (every head cell as printed, with its units, "
                       f"over the columns it stands over); dig-a structure {el.ref} --apply s.txt --seen \"…\". A table printed with no "
                       f"column head: dig-a header {el.ref} --none \"what the page shows\"")
        lo = label_only_rows(st)
        if lo:
            out.append(f"{el.ref}: {len(lo)} lines with no figure and no row role ({', '.join(lo)}): say what "
                       f"each is: dig-a role {el.ref}/ROW --as section --wide (a heading across the table), item, units, note, total, or data")
        out += once_items(el, st)
    return out


def _refused_before(st: dict, gid: str, rows: list[str]) -> bool:
    from . import structure
    got = structure.gathers(st)
    texts = set(structure.text_columns(st))
    g = next(x for x in got if x["id"] == gid)
    mine = structure.word_points(st, g, texts)
    lv, cols, rs = min(p["level"] for p in mine), {p["col"] for p in mine}, set(rows)
    for h in got:
        if h is g:
            continue
        hs, theirs = set(h["applies"]), [q for q in structure.word_points(st, h, texts) if q["col"] in cols]
        if (set(g["rows"]) < hs and theirs and not rs <= hs) or (h["rows"][0] in rs and h["rows"][0] not in g["rows"]
                                                                  and any(q["level"] <= lv for q in theirs)):
            return True
        if set(h["rows"]) & rs and not set(h["rows"]) <= rs and not rs <= set(h["rows"]):
            return True
    return False


def short_before(st: dict, gx: list[dict]) -> list[dict]:
    from . import structure
    return [x for x in gx if x["how"] == "recorded" and (x.get("rule") or 1) < structure.APPLIES_RULE
            and len(x["proposed"]) > len(x["applies"]) and _refused_before(st, x["gather"], x["proposed"])]


def short_said(ref: str, sb: list[dict]) -> tuple[str, str, list[str]]:
    what = (f"{len(sb)} labels recorded to apply to fewer lines than the page gives, when dig-a refused the longer extent (its rule "
            f"before 2026-12-03, now put right): " + few([f"{x['gather']} '{x['points'][0]['text']}' recorded through {x['applies'][-1]}, "
                                                          f"the page gives {x['proposed'][-1]}" for x in sb]))
    fix = (f"look at the print (dig-a view {ref}/ROW) and dig-a applies {ref} (the sums of each group's own lines); record what each "
           f"applies to again: dig-a applies {ref} --gather rFIRST..rLAST --through ROW --seen \"…\" (the page's extent, or its own last "
           f"line again where the totals after it are not its own)")
    return what, fix, [f"{x['printed'][0]}/{x['points'][0]['col'] or 'margin'}" for x in sb]


def once_items(el, st: dict) -> list[str]:
    """Hand-in (a book that records gathers, [refresh] gathers = true): the figures stored on one line of a brace's lines, the only
    one in their column there (structure.lone_figures), neither held for the lines nor answered as the line's own (dig-a looked)."""
    from . import looked as _Lk, structure
    if not gathers_on(el.ref.slug):
        return []
    try:
        lf = structure.lone_figures(st)
    except Exception:          # noqa: BLE001
        return []
    where = str(el.ref)
    out = []
    try:
        gx = structure.groups(st, numfmt.of(el.ref.slug))
    except Exception:          # noqa: BLE001
        gx = []
    gp = structure.open_of(gx)
    sb = short_before(st, gx)
    if sb:
        what, fix, cells = short_said(where, sb)
        key = _Lk.key_of("shortened", where, cells)
        if (where, key) not in _Lk.answers(el.ref.slug):
            out.append(f"{where}: {what}. {fix}; or, the totals being the enclosing label's: dig-a looked {where} --item {key} "
                       "--seen \"…\" --because \"…\"")
    gc = [x for x in gx if x.get("crosses")]
    if gc:
        cells = [f"{x['printed'][0]}/{x['points'][0]['col'] or 'margin'}" for x in gc]
        if (where, _Lk.key_of("groups", where, cells)) not in _Lk.answers(el.ref.slug):
            out.append(f"{where}: {len(gc)} labels printed once for several lines whose recorded lines cut through another's ("
                       + ", ".join(f"{x['gather']} '{x['points'][0]['text']}'" for x in gc[:6]) + (" …" if len(gc) > 6 else "")
                       + f"). dig-a applies {where} says where; record the brace or span again over the lines the print shows "
                       f"(dig-a brace {where}/rFIRST --through rLAST --clear, then again), or, the record being right: dig-a looked {where} "
                       f"--item {_Lk.key_of('groups', where, cells)} --seen \"…\" --because \"…\"")
    if gp:
        out.append(f"{where}: {len(gp)} labels printed once for several lines have lines after them printed for them, not said ("
                   + ", ".join(f"{x['gather']} '{x['points'][0]['text']}' through {x['proposed'][-1]}" for x in gp[:6]) + (" …" if len(gp) > 6 else "")
                   + f"). dig-a applies {where} lists the evidence; after a look at the page: dig-a applies {where} --accept all --seen \"…\", "
                   "or --gather rFIRST..rLAST --through ROW for each (its own last line where it applies to its own lines alone)")
    if not lf:
        return out
    cells = [f"{x['row']}/{x['col']}" for x in lf]
    key = _Lk.key_of("once", where, cells)
    if (where, key) in _Lk.answers(el.ref.slug):
        return out
    return out + [f"{where}: {len(lf)} figures stored on one line of a brace's lines, the only one in their column there ("
            + ", ".join(f"{x['row']}/{x['col']} '{x['value']}'" for x in lf[:6]) + (" …" if len(lf) > 6 else "")
            + f"). A figure the print sets once beside several lines (a mean at a brace's point, between two lines; one mean for several "
            f"goods) is held for them where it is stored: dig-a structure {where} --propose lists each as a 'figure' line to check against "
            f"the page and uncomment ('of' the lines it is taken over where not those), then dig-a structure {where} --apply FILE --seen "
            f"\"…\" (or dig-a brace {where}/rFIRST --through rLAST --figure ROW/COL [--of ROWS] --seen …). Where each is printed on its own "
            f"line: dig-a looked {where} --item {key} --seen \"what is printed there\" --because \"why it is that line's own\""]


_SUM_SAID = re.compile(r"\badd(s|ed|ing)?( up)? to\b|\bclos(e|es|ed|ing)\b|\bcolumn sums?\b|\bsums? to\b|\btotal (agrees|checks)\b", re.I)
_NOT = re.compile(r"\b(not|no|nor|never|neither|without|unless)\b|n't\b", re.I)


def speaks_of_sum(text: str | None) -> bool:
    t = text or ""
    return any(not _NOT.search(t[max(0, m.start() - 30):m.start()]) for m in _SUM_SAID.finditer(t))


def _flat(v) -> str:
    return re.sub(r"[\s   ]", "", str(v if v is not None else ""))


def left_items(el, st: dict) -> list[dict]:
    ref = str(el.ref)
    out = []
    for i in st["issues"].values():
        r, c = i.get("row"), i.get("col")
        if not (r and c) or i.get("found_by") == "check:unclaimed":
            continue
        v = (st["rows"].get(r) or {}).get(c)
        held = v is not None and "?" in str(v)
        sg = st["suggestions"].get((r, c)) or {}
        if not i.get("open") and not (held and sg.get("issue") == i["id"]):
            continue
        use = i.get("use") if i.get("open") else sg.get("value")
        if use is None:
            continue
        why = list(i.get("why") or [])
        ev = ",".join(i.get("evidence") or []) or "close-look"
        if i.get("open") and set(why) & {"misprint", "rounding"} and v is not None and _flat(use) == _flat(v):
            mis = "misprint" in why
            out.append({"kind": "slip", "cell": f"{r}/{c}", "issue": i["id"],
                        "said": f"'{v}': why {'misprint' if mis else 'rounding'}, and the value to use is what the cell prints",
                        "command": f"dig-a confirm {ref} --issue {i['id']} --outcome \"{'misprint kept' if mis else 'not an error'}\" "
                                   f"--why {','.join(why)} --evidence {ev} --seen \"what you see printed\" --note \"…\""})
            continue
        if not i.get("settles") and not sg.get("settles") and speaks_of_sum(i.get("decision") if i.get("open") else sg.get("text")):
            out.append({"kind": "sum-claim", "cell": f"{r}/{c}", "issue": i["id"],
                        "said": f"'{v}', to use {use}, said to close a sum: '{str(i.get('decision') or sg.get('text') or '')[:160]}'",
                        "command": f"dig-a decide {ref}/{r}/{c}" + (f" --issue {i['id']}" if i.get("open") else "")
                                   + f" --decision \"…\" --use {use} --settled-by sum:TOTAL=PART+PART+… --why {','.join(why) or 'sum-off'} "
                                   f"--evidence column-sum"})
    return out


def left_lines(slug: str, unit: dict) -> list[str]:
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=set(unit.get("pages") or [])):
        try:
            st = el.state()
            if not _live(el, st):
                continue
            got = left_items(el, st)
        except Exception:          # noqa: BLE001
            continue
        for x in got:
            out.append(f"  [{x['kind']}] {el.ref}/{x['cell']} {x['issue']} {x['said']}: {x['command']}")
    return out


def _sum_state(el, i: dict, evs: list) -> str | None:
    d = i.get("detail") or {}
    if d.get("norel"):
        return None if any(e["event"] in ("decide", "note") and e.get("issue") == i["id"] for e in evs) else "unexplained"
    last_explain = max((e["n"] for e in evs if e["event"] == "explain" and e.get("issue") == i["id"]), default=0)
    looked = any(e["event"] in ("decide", "note") and e.get("issue") == i["id"] and e["n"] > last_explain for e in evs)
    if not d.get("tried"):
        return None if looked and last_explain else "untried"
    if looked:
        return None
    return "proposed" if d.get("explain") else "unexplained"


def _pairs(a: str, b: str) -> list[tuple[str, str]]:
    return [(x, y) for x, y in zip(a, b) if x != y] if len(a) == len(b) else []


_HABITS: dict = {}


def ocr_habits(slug: str) -> dict:
    from . import pin, viewer
    from .element import all_elements
    import time
    if slug in _HABITS and time.time() - _HABITS[slug][2] < 120:
        return _HABITS[slug][1]
    root = lib.source_dir(slug) / "pages"
    sig = sum(int(f.stat().st_mtime) for f in root.glob("*/*/pin.json")) + sum(int(f.stat().st_mtime) for f in root.glob("*/*/events.jsonl"))
    if slug in _HABITS and _HABITS[slug][0] == sig:
        _HABITS[slug] = (sig, _HABITS[slug][1], time.time())
        return _HABITS[slug][1]
    n: dict = {}
    for el in all_elements(slug):
        evs = el.events()
        st = el.state(events=evs)
        if st["kind"] != "table" or not st["base"]:
            continue
        for e in evs:
            if e["event"] == "correct" and e.get("seen"):
                for p in _pairs(pin.dg(pin.main_fig(e.get("before") or "")), pin.dg(pin.main_fig(e.get("after") or ""))):
                    n.setdefault(p, [0, 0])[1] += 1
        side = pin.load(el, st)
        if not side or side["stale"]:
            continue
        chk = viewer._checked(el, st, evs)
        for c in side["cells"]:
            if c.get("status") in viewer.OCR_OFF and viewer._k(c["row"], c["col"]) in chk:
                d = pin.dg(pin.main_fig((st["rows"].get(c["row"]) or {}).get(c["col"]) or ""))
                for p in _pairs(d, pin.dg(c.get("token") or "")):
                    n.setdefault(p, [0, 0])[0] += 1
    _HABITS[slug] = (sig, n, time.time())
    return n


OCR_HABIT_MIN = 3


def _one_off(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) != 1:
        return False
    lo, hi = (a, b) if len(a) < len(b) else (b, a)
    return any(hi[:i] + hi[i + 1:] == lo for i in range(len(hi)))


def holding_cells(st: dict, dec: bool, tol) -> set:
    return set(holding_sums(st, dec, tol))


def holding_sums(st: dict, dec: bool, tol, every: bool = False) -> dict:
    from . import checks
    out: dict = {}

    def put(cells, holds=True):
        if not cells:
            return
        s = {"total": list(cells[0]), "members": [list(x) for x in cells[1:]], "holds": holds}
        for x in cells:
            cur = out.get(tuple(x))
            if cur is None or (holds and not cur["holds"]):
                out[tuple(x)] = s
    rows, cols = list(st["rows"]), [c["id"] for c in st["columns"]]
    for r in checks.table_sums(st, dec, tol):
        if r.get("terms"):
            if r["matches"] == 1 or every:
                put([(x, y) for x, y, _ in r["terms"]["total"] + r["terms"]["members"]
                     if checks.number((st["rows"].get(x) or {}).get(y), dec) is not None], r["matches"] == 1)
            continue
        off = {(b["row"], b["col"]) for b in (r.get("bad") or []) + (r.get("near") or []) + (r.get("rate") or [])}
        if r["axis"] == "rows":
            lines = [(c, [(r["total"], c)] + [(m, c) for m in r["members"]]) for c in cols]
            bad_at = {c for (_, c) in off}
        else:
            lines = [(x, [(x, r["total"])] + [(x, m) for m in r["members"]]) for x in rows]
            bad_at = {x for (x, _) in off}
        for at, cells in lines:
            if at in bad_at and not every:
                continue
            nums = [checks.number((st["rows"].get(x) or {}).get(y), dec) for x, y in cells]
            if nums[0] is None or all(v is None for v in nums[1:]):
                continue
            put([(x, y) for (x, y), v in zip(cells, nums) if v is not None], at not in bad_at)
    if not every:
        out = {k: v for k, v in out.items() if v["holds"]}
    return out


# print-fact: an OCR box that clips or overruns a figure's edge loses or gains a digit there
def _one_off_inside(a: str, b: str) -> bool:
    if not _one_off(a, b):
        return False
    lo, hi = (a, b) if len(a) < len(b) else (b, a)
    return not (hi[1:] == lo or hi[:-1] == lo)


OCR_EVIDENCE = ("an engine reads the settled value", "the sums hold with the settled value")


# print-fact: the OCR reads punctuation at a word's edges, and a printed thousands mark as a colon
def _parts_read(word: str) -> str:
    w = re.sub(r"^[^\w$]+|[^\w$]+$", "", str(word or "").strip())
    return re.sub(r"[:：]", ".", w)


def ocr_worth(c: dict, value: str, engine_words: dict, open_doubt: bool, habits: dict, in_sum: bool = False,
              neighbours: tuple = (), fmt=None) -> tuple[bool, str]:
    from . import pin
    if open_doubt:
        return False, "an open doubt on it"
    d = pin.dg(pin.main_fig(value or ""))
    words = [x for x in [c.get("token")] + [w for w in engine_words.values() if w]
             + [v for k, v in (c.get("crop") or {}).items() if k != "dpi" and isinstance(v, str)] if x]
    reads = [pin.dg(x) for x in words]
    reads = [r for r in reads if r]
    if not d or not reads:
        return False, "no figure read"
    if d in reads:
        return False, "an engine reads the settled value"
    if fmt is not None and value and any(numfmt.reads_parts(str(value), _parts_read(w), fmt) for w in words):
        return False, "an engine reads the settled value"
    if in_sum:
        return False, "the sums hold with the settled value"
    same = sorted({r for r in reads if len(r) == len(d)})
    if len(same) > 1:
        return False, "the engines disagree among themselves"
    # print-fact: the OCR reads a printed rule as a 1, and one engine may drop a digit another reads
    if not same:
        other = sorted({r for r in reads if reads.count(r) >= 2 and _one_off_inside(d, r)})
        if not other:
            return False, "no read of the same length"
        alt, why = other[0], f"two reads agree on {other[0]} (a digit more or less)"
    else:
        alt = same[0]
        if alt in neighbours:
            return False, "the OCR read the line above or below"
        ps = _pairs(d, alt)
        if len(ps) > 2:
            return False, "a word of another figure"
        if ps and all((habits.get(p) or [0, 0])[0] >= OCR_HABIT_MIN and (habits.get(p) or [0, 0])[0] >= 3 * (habits.get(p) or [0, 0])[1] for p in ps):
            return False, "a confusion the OCR is known for in this book (" + ", ".join(f"{a} read as {b}" for a, b in ps) + ")"
        why = f"the reads agree on {alt}"
    return True, why


def unit_times(slug: str) -> dict:
    from . import harness as H
    out = {}
    for e in H.events(slug):
        u = e.get("unit")
        if not u:
            continue
        d = out.setdefault(u, {"accepted": None, "refreshed": None, "refreshes": 0, "claimed": None, "refreshed_system": None})
        if e["event"] == "done":
            d["accepted"] = d["accepted"] or e["at"]
            d["last_done"] = e["at"]
        elif e["event"] == "refresh_claimed":
            d["claimed"] = e
        elif e["event"] in ("refreshed", "refresh_released"):
            if e["event"] == "refreshed":
                d.update(refreshed=e["at"], refreshes=d["refreshes"] + 1, refreshed_system=e.get("system"))
            d["claimed"] = None
    for d in out.values():
        d["since"] = max(x for x in (d.get("last_done"), d["refreshed"], "") if x is not None) or None
    return out


def checklist(slug: str, unit: dict, times: dict | None = None, all_lessons: list | None = None, steps: list | None = None,
              pre: tuple | None = None, handin: bool = True, owed: dict | None = None) -> dict:
    from . import harness as H
    uid, pages = unit["id"], set(unit.get("pages") or [])
    times = times if times is not None else unit_times(slug)
    t = times.get(uid) or {}
    since = t.get("since")
    steps = project_steps() if steps is None else steps
    items, stays = pre if pre is not None else unit_items(slug, unit)
    owing: list = []
    found = handin_problems(slug, unit) if handin else list((owed or {}).get("failed") or [])
    when = "" if handin else (f" (found {str(owed.get('at'))[:16]}" + (f" after {owed['after']}" if owed.get("after") else "")
                              + f"; the unit's own list runs the check again: dig-a harness refresh-list {slug} {uid})") if found else ""
    for p in found:
        m = re.search(rf"{re.escape(slug)}/p\d+[^\s:,;)]*", p)
        _adder(slug, uid, owing, stays, {})("handin", m.group(0) if m else f"{slug} {uid}", p + when, f"what the line says settles it; dig-a "
                                            f"harness done {slug} {uid} --refresh --dry-run lists what is left as you go")
    items = owing + list(items)
    add = _adder(slug, uid, items, stays, {})
    for c in H.unit_comments(slug, unit):
        add("comments", f"p{c.get('page')} {c.get('ref') or ''}".strip(), f"comment {c['id']}: {' '.join(str(c.get('text') or '').split())[:200]}",
            f"act on it and answer: dig-a comments {slug} --answer {c['id']} --text \"…\" (cause first: AGENTS.md)")
    from . import misfits as _MF         # a claim that the book's check does not fit, refused by the book's step since the unit's hand-in
    for c in _MF.refused_since(slug, pages, since):
        add("misfit", c["ref"], f"claim {c['id']} refused by the book's step: {c.get('how')} (the unit said: {c.get('because')})",
            "look at the place on the print and record what it shows (dig-a fix … --seen, or what the step's answer names); the book's "
            "check runs on it again at hand-in")
    all_lessons = lessons() if all_lessons is None else all_lessons
    applied, checked, fixes = [], [], []
    kinds_here = {}
    for it in items:
        kinds_here.setdefault(it["kind"], []).append(it)
    for L in all_lessons:
        if not reaches(L, slug, pages, since):
            continue
        hit = [k for k in L["kinds"] if k in kinds_here]
        if L["source"] == "complaint":
            hit = [k for k in hit if k in ("structure", "roles", "pins", "ocr", "sums")]
            if hit and L.get("status") == "fixed":
                for k in hit:
                    for it in kinds_here[k]:
                        it.setdefault("tool_fixes", []).append(L["id"])
                fixes.append(L["id"])
            continue
        if hit:
            for k in hit:
                for it in kinds_here[k]:
                    it.setdefault("lessons", []).append({"id": L["id"], "words": L["words"][:200]})
            applied.append(L["id"])
        elif not L["kinds"] and L["source"] == "comment" and not L["no_error"] and not (L["open"] and L["slug"] == slug and L.get("page") in pages):
            add("lesson", L["ref"] or f"{L['slug']} p{L['page']}", f"check whether this applies here: {L['id']} said \"{L['words'][:240]}\"",
                "look for the same thing on this unit's pages; fix it if it is there, say in the report what you found",
                lessons=[{"id": L["id"], "words": L["words"][:200]}])
            applied.append(L["id"])
        else:
            checked.append(L["id"])
    acc_step = version_at(t.get("accepted"), steps)
    since_step = version_at(since, steps)
    return {"slug": slug, "unit": uid, "title": unit.get("title", ""), "pages": sorted(pages), "accepted": t.get("accepted"),
            "refreshed": t.get("refreshed"), "refreshes": t.get("refreshes", 0), "refreshed_system": t.get("refreshed_system"),
            "since": since, "step_accepted": acc_step, "step_since": since_step, "step_now": len(steps),
            "steps_behind": len(steps) - since_step, "items": items, "counts": _counts(items), "stays": stays,
            "lessons_applied": sorted(set(applied)), "lessons_not_applying": sorted(set(checked)), "tool_fixes": sorted(set(fixes)),
            "claimed": (t.get("claimed") or {}).get("by")}


def handin_problems(slug: str, unit: dict) -> list[str]:
    import contextlib
    import io
    from . import harness as H
    if not H.path(slug).exists():
        return []
    with contextlib.redirect_stdout(io.StringIO()):
        return H.verify(slug, unit, H.load(slug), fresh=True)


def unit_items(slug: str, unit: dict) -> tuple[list[dict], list[dict]]:
    from . import track
    return track.cached(slug, "checklist", _unit_key(unit), lambda: _unit_items(slug, unit))


def _unit_items_one(args):
    slug, unit = args
    return unit_items(slug, unit)


def unit_items_all(slug: str, units: list[dict]) -> dict:
    from . import track
    out, todo = {}, []
    for u in units:
        k = track.kept(slug, "checklist", _unit_key(u))
        if k is not None:
            out[u["id"]] = k[0]
        else:
            todo.append(u)
    workers = min(len(todo), int(os.environ.get("DIGA_RECHECK_WORKERS") or min(12, os.cpu_count() or 1)))
    if workers < 2:
        return out
    from concurrent.futures import ProcessPoolExecutor
    try:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            got = list(ex.map(_unit_items_one, [(slug, u) for u in todo]))
    except Exception:          # noqa: BLE001
        return out
    out.update({u["id"]: g for u, g in zip(todo, got)})
    return out


def _unit_key(unit: dict):
    return ("unit_items", sorted((k, repr(v)) for k, v in unit.items()))


def _adder(slug: str, uid: str, items: list, stays: list, answered: dict):
    from . import looked as _Lk

    def add(kind, where, what, fix, ask=None, check=None, **kw):
        if ask:
            key = _Lk.key_of(ask, where, kw.pop("fact", None) or kw.get("cells") or [])
            a = answered.get((where, key))
            why_not = check() if a and check else None
            if a and why_not:
                what += f" (answered before by {a.get('by')}, asked again: {why_not})"
            elif a:
                stays.append({"kind": kind, "where": where, "key": key, "what": what, "by": a.get("by"), "because": a.get("because")})
                return
            kw["key"] = key
            fix += (f" Looked, and the page is right as it stands: dig-a looked {where} --item {key} --seen \"what is printed there\" "
                    f"--because \"why it stays\" (it is asked again only if the fact changes)")
        every = kw.pop("every", None)
        if CUT.search(f"{where} {what}") or kw.get("clipped"):
            kw["every"] = [str(x) for x in (every if every is not None else kw.get("cells") or [])]
            what += f" (every one: dig-a harness refresh-list {slug} {uid} --all)"
        elif every is not None and kw.get("show_every"):
            kw["every"] = [str(x) for x in every]
        items.append({"kind": kind, "where": where, "what": what, "why": KIND_WHY[kind], "fix": fix, **kw})
    return add


def key_forms(el, st: dict) -> dict:
    import glob
    import json
    from pathlib import Path
    from . import printed as P
    from .element import match_cols, match_rows
    slug = el.ref.slug
    fmt, conv, keys = numfmt.of(slug, el.ref), P.convention(slug), el.keys(st)
    stored = {}
    for row, cells in st["rows"].items():
        for col, v in cells.items():
            p = P.read(v or "", keys.get((row, col)), marked=(st.get("marked") or {}).get((row, col)), fmt=fmt)
            f = P.form_of(p)
            if f:
                stored[(row, col)] = (str(v or ""), keys.get((row, col)), f)
    said: dict = {}
    retired = set(el.retired_readings())
    for path in sorted(glob.glob(str(Path(el.dir) / "readings" / "*.json"))):
        rid = Path(path).stem
        if rid in retired or not stored:
            continue
        rd = json.loads(Path(path).read_text(encoding="utf-8"))
        if rd.get("kind", "table") != "table" or not rd.get("rows") or not rd.get("columns"):
            continue
        try:
            rowmap, colmap = match_rows(st, rd, fmt), match_cols(st, rd)
        except Exception:          # noqa: BLE001
            continue
        theirs = {r["id"]: r for r in rd["rows"]}
        moved = (rd.get("method") or {}).get("footnote_keys_moved_out") or {}
        for (row, col) in stored:
            r, c = theirs.get(rowmap.get(row)), colmap.get(col)
            if r is None or c is None:
                continue
            mk = (r.get("marked") or {}).get(c)
            p = P.read(mk, fmt=fmt) if mk else P.read(r["cells"].get(c) or "", (moved.get(r["id"]) or {}).get(c), fmt=fmt)
            for k, f in P.form_of(p).items():
                if f[0]:
                    said.setdefault((row, col, k), {}).setdefault(f, []).append(rid)
    out = {"reading": [], "convention": [], "as_read": [], "convention_form": conv}
    for (row, col), (v, key, forms) in stored.items():
        for k, f in forms.items():
            up = said.get((row, col, k)) or {}
            best = max(up, key=lambda x: len(up[x]), default=None)
            cell = {"cell": f"{row}/{col}", "key": k, "stored": P.form_name(*f)}
            if conv and f != conv and set(up) == {conv}:
                out["as_read"].append(dict(cell, read=P.form_name(*conv), readings=up[conv]))
            elif conv and f != conv:
                out["convention"].append(dict(cell, **({"conflict": sorted(P.form_name(*x) for x in up)} if len(up) > 1 else {})))
            elif not conv and best and best != f and not f[0]:
                out["reading"].append(dict(cell, read=P.form_name(*best), readings=up[best]))
    return out


def _key_items(add, el, st: dict, ref: str) -> None:
    from . import printed as P
    try:
        kf = key_forms(el, st)
    except Exception:          # noqa: BLE001
        return
    rd, cv, ar, conv = kf["reading"], kf["convention"], kf["as_read"], kf["convention_form"]
    if ar:
        add("keys", ref, f"{len(ar)} keys stored otherwise than the book's recorded form ({P.form_name(*conv)}) that a reading wrote "
            f"in that form: " + few([f"{x['cell']} {x['key']} {x['stored']}" for x in ar], 6),
            f"no look needed: dig-a key {ref} --respell \"{P.form_name(*conv)}\" --as-read --seen \"the book's key form and the "
            f"readings\" (only these cells, only their spelling)", cells=[x["cell"] for x in ar])
    if not rd and not cv:
        return
    forms = sorted({x["read"] for x in rd})
    said = []
    if rd:
        said.append(f"{len(rd)} keys stored on the line ({few(sorted({x['stored'] for x in rd}), 3)}) that a reading wrote "
                    f"{' or '.join(forms)}: " + few([f"{x['cell']} {x['key']}" for x in rd], 6))
    if cv:
        said.append(f"{len(cv)} keys stored otherwise than the book's recorded form ({P.form_name(*conv)}) that no reading wrote so, "
                    f"or readings write otherwise among themselves: " + few([f"{x['cell']} {x['key']} {x['stored']}" for x in cv], 6))
    add("keys", ref, "; ".join(said),
        f"look at one crop of the table's keys (dig-a view {ref}/ROW): the form the print shows, the whole table: dig-a key {ref} "
        f"--respell \"{forms[0] if forms else P.form_name(*conv)}\" --seen \"…\" (only the spelling changes, never which key); a cell "
        f"printed otherwise: dig-a key {ref}/ROW/COL --set … --seen …",
        cells=[x["cell"] for x in rd + cv])


def _legend_items(add, el, st: dict, ref: str) -> None:
    from . import legend as G
    try:
        un, unc = G.unexplained(el, st), G.uncarried(el, st)
    except Exception:          # noqa: BLE001
        return
    for u in un:
        add("legend", ref, f"{u['n']} cells print {u['mark']} and the book's legend does not say what it means: " + few(u["cells"]),
            G.problems_fix(el, u, st), cells=u["cells"])
    from . import shown
    for e in G.in_force(el).values():
        if e.shown() and shown.stale_here(e, el, st):
            add("legend", ref, f"{e.id} gives {e.mark.say()} a meaning no line prints, inferred from the book's sums before this table was "
                f"read as it stands now", f"measure it again: dig-a legend {el.ref.slug} --remeasure {e.id} (out of force where the sums "
                f"no longer show it)")
    for e in G.entries(el.ref.slug):
        if e.shown() and not e.holds and any(u["mark"] == e.mark.say() for u in un):
            add("legend", ref, f"{e.id} was inferred from the sums for {e.mark.say()}, and they no longer show it: {e.why_not}",
                f"find the line that prints what it means, or record that nothing explains it; then drop {e.id} (dig-a legend "
                f"{el.ref.slug} --drop {e.id} --reason \"…\")")
    for u in unc:
        add("legend", ref, f"{u['entry']} gives {u['mark']} the meaning {u['words']!r} here ({u['at']}) and no stored cell carries the mark",
            f"look at the print strip by strip (dig-a view {ref}); where the mark is printed and the cell lost it, record it as printed "
            f"(type: dig-a fix {ref}/ROW/COL --to FIG --seen \"*FIG*\" --reason \"printed italic\"); if no cell prints it, say so in the report")


def unboxed_labels(el, st: dict) -> list[dict]:
    from . import pin
    side = pin.load(el, st) if pin.sidecar_path(el).exists() else None
    why = pin.unplaced_reasons(el, st)
    if not side or side.get("stale"):
        return [{"gather": g["id"], "row": g["rows"][0], "text": p["text"]} for g, p in pin.label_points(st)
                if g["id"] not in pin.label_hand(el, st) and (g["rows"][0], pin.LABEL_KEY + g["id"]) not in why]
    return [l for l in side.get("labels") or [] if not l.get("box") and (l["row"], pin.LABEL_KEY + l["gather"]) not in why]


def gathers_on(slug: str) -> bool:
    from . import harness as H
    try:
        return bool((H.load(slug).get("refresh") or {}).get("gathers"))
    except lib.DigaError:
        return False


def _unit_items(slug: str, unit: dict) -> tuple[list[dict], list[dict]]:
    from . import checks, cite, explain, harness as H, pin, reasons, structure, typed as _typed, viewer
    from .element import all_elements
    from . import looked as _Lk
    uid, pages = unit["id"], set(unit.get("pages") or [])
    items: list[dict] = []
    answered = _Lk.answers(slug)
    stays: list[dict] = []
    add = _adder(slug, uid, items, stays, answered)
    names_missing, pins_by_page, live = [], {}, []
    pairs: list = []
    page_reading: dict = {}
    flat_pages: dict = {}
    tables_unheld: dict = {}
    joins_by_text: dict = {}
    old_dashes: dict = {}
    parts_by_page: dict = {}
    for el in all_elements(slug, pages=pages):
        evs = el.events()
        st = el.state(events=evs)
        if not _live(el, st):
            continue
        ref = str(el.ref)
        live.append(el)
        if not st.get("name"):
            names_missing.append(ref)
        is_table = st["kind"] == "table" and el.ref.element not in SKIP_EL and bool(st["rows"])
        try:
            from . import items as I
            rep = I.repeats_table(el, st)
        except Exception:          # noqa: BLE001
            rep = {}
        if rep:
            tab = sorted(set(rep.values()))[0]
            add("structure", ref, f"{len(rep)} lines are printed inside the table {tab} (its column heads typed here again as text): {few(sorted(rep))}",
                f"check that {tab} holds them as its printed head (dig-a structure {tab}; record what is missing: dig-a header …), then take each line out here: "
                f"dig-a drop {ref}/ROW --seen \"where the line is printed (in the table head)\" --reason \"the table's printed head, held by {tab}\"", cells=sorted(rep), ask="head-again",
                fact=[tab] + [f"{r}:{' '.join(str(v or '') for v in st['rows'][r].values())}" for r in sorted(rep)])
        try:
            again = I.rows_that_are_the_head(st)
        except Exception:          # noqa: BLE001
            again = []
        if again:
            try:
                places = {r: I.head_row_place(el, st, r) for r in again}
            except Exception:          # noqa: BLE001
                places = {}
            said = "; ".join(f"{r} is printed at y≈{p['row_y'][0]}-{p['row_y'][1]}‰, " + ("ON the table's printed head (" + p["why"] + f", head's lowest line at y≈{p['head_y'][0]}-{p['head_y'][1]}‰)"
                             if p["where"] == "head" else f"below the head ({p['why']})") for r, p in places.items() if p)
            on_head = [r for r, p in places.items() if p and p["where"] == "head"]
            add("structure", ref, f"{len(again)} row{'s' if len(again) > 1 else ''} ({few(again, 6)}) say, cell for cell, what the table's recorded "
                "printed header says over the same columns: the head typed again as a row of the table" + (f". Where: {said}" if said else ""),
                f"look (dig-a show {ref}; dig-a view {ref}). A table's head is recorded once, as its printed header. If the row is the head: "
                f"record in the header what the row has and the header lacks (a stub column's head: dig-a header {ref} --set …), then "
                f"dig-a drop {ref}/ROW --seen \"the printed head line\" --reason \"the table's printed head, held by its header\". If the print "
                f"really repeats the line inside the table (a head printed again half-way down, a line of units), it stays: an answer says so, "
                f"and it holds only for a row printed below the head (a row that stands on the head is the head; if its boxes are wrong, "
                f"box it where the repeated line is printed first)", cells=again,
                ask="head-row", fact=[f"{r}:{' '.join(str(v or '') for v in st['rows'][r].values())}" for r in again],
                check=(lambda on=tuple(on_head): f"{', '.join(on)} stand{'s' if len(on) == 1 else ''} on the table's printed head, so the "
                       "line is not printed again in the table" if on else None))
        try:
            per = I.period_head_rows(st) if is_table else []
        except Exception:          # noqa: BLE001
            per = []
        for g in per:
            said_ = " | ".join(" ".join(str(v).split()) for v in g["cells"].values())
            what_ = (f"{g['row']} prints column heads, not figures ('{said_[:90]}'): periods or the header's own heads, "
                     f"{'directly under the recorded header, as the first line of the body' if g['first'] else 'inside the body, for the lines below it'}, "
                     "left as a line of data with no role (sums, figure checks and exports read it as figures)")
            if g["first"]:
                fix_ = (f"look (dig-a view {ref}). Column heads are recorded once, as the table's printed header (docs/faithful.md): record this "
                        f"line's texts as the header's lowest level, under the heads above them (dig-a structure {ref} --propose > s.txt; add a line "
                        f"'^N TEXT = COLUMN' for each of its cells; dig-a structure {ref} --apply s.txt --seen \"…\"), then take the line out: "
                        f"dig-a drop {ref}/{g['row']} --seen \"the head line as printed\" --reason \"the table's printed head, held by its header\"")
            else:
                fix_ = (f"look (dig-a view {ref}). A line of column heads printed inside the table (a block's own periods) stays where it is "
                        f"printed, with role head: dig-a role {ref}/{g['row']} --as head (no data line; the lines below it, down to the next "
                        f"head line, take its texts as their column heads in the export)")
            fix_ += ". If its figures only look like years (a country's 1.754 stored as 1754), it is data and stays."
            add("structure", ref, what_, fix_, cells=[g["row"]], ask="period-line",
                fact=[f"{g['row']}:{' '.join(str(v or '') for v in st['rows'][g['row']].values())}"])
        try:
            out_h = I.head_lines_outside(el, st)
        except Exception:          # noqa: BLE001
            out_h = {}
        for tab in sorted(set(out_h.values())):
            rs = sorted(r for r, t_ in out_h.items() if t_ == tab)
            said_rs = [f"{r} '" + " ".join(str(v or "") for v in st["rows"][r].values()).split("|", 1)[-1].strip()[:40] + "'" for r in rs]
            add("structure", ref, f"{len(rs)} lines stand inside the table {tab} as the page's layout sees it, above the head the table records, and its head "
                "does not hold them: " + few(said_rs, 6, "; "),
                f"look (dig-a view {tab} --pad 30). If they are the table's column heads (the upper line of a head of two lines, a unit over the "
                f"columns), they belong to the table: record them in its printed header (dig-a structure {tab}; dig-a header {tab} --set …), then "
                f"take the lines out here (dig-a drop {ref}/ROW --seen \"…\" --reason \"the table's printed head, held by {tab}\"). If they are a "
                f"title or a note above the table, they stay", cells=rs, ask="head-outside", every=said_rs,
                fact=[tab] + [f"{r}:{' '.join(str(v or '') for v in st['rows'][r].values())}" for r in rs])
        try:
            from . import blocks as _B
            rd0 = el.reading(st["base"]) if st["kind"] == "text" and st.get("base") else {}
            m0 = rd0.get("method") or {}
            if m0.get("reader") == "vlm" and not _B.is_blocks_reading(rd0) and str(m0.get("prompt_version") or "") < TEXT_AS_PRINTED:
                hy = hyphens_for_dashes(rd0.get("rows") or [], st["rows"])
                if hy:
                    old_dashes[ref] = (str(m0.get("prompt_version") or ""), hy, False)
        except Exception:          # noqa: BLE001
            pass
        try:
            from . import blocks as _B, items as _I, pin
            pairs.append((el, st))
            if build_part(el, st):
                parts_by_page.setdefault(el.ref.page, []).append(str(el.ref))
            if page_build(el, st):
                said = {r: v for r, v in (st.get("struct") or {}).items()}
                named = {ref_ for row_, ref_ in _B.held_parts(el.reading(st["base"])) if ref_ and not ("part" in said.get(row_, {}))}
                named |= {v["part"] for v in said.values() if v.get("part")}
                page_reading[el.ref.page] = (str(el.ref), named)
                try:
                    from . import lines as _L
                    bad = [(r, L["join"]) for r, ls in (_L.view(el, st).get("lines") or {}).items() for L in ls if L.get("join")]
                    if bad:
                        joins_by_text[str(el.ref)] = bad
                except Exception:          # noqa: BLE001
                    pass
                for r_ in el.reading(st["base"]).get("rows") or []:
                    if r_.get("role") == "table" and not (said.get(r_["id"], {}).get("part") or r_.get("part")):
                        tables_unheld.setdefault(str(el.ref), []).append((r_["id"], r_.get("box"), str(r_.get("said") or "")[:50]))
                rd_rows = el.reading(st["base"]).get("rows") or []
                try:
                    pv = str((el.reading(st["base"]).get("method") or {}).get("prompt_version") or "")
                    if pv < TEXT_AS_PRINTED:
                        hy = hyphens_for_dashes([{**r, "part": r.get("part") or said.get(r["id"], {}).get("part")} for r in rd_rows], st["rows"])
                        if hy:
                            old_dashes[str(el.ref)] = (pv, hy, True)
                except Exception:          # noqa: BLE001
                    pass
                if len(rd_rows) >= 4 and not any(r.get("path") or r.get("column") for r in rd_rows) and not any("path" in v for v in said.values()):
                    flat_pages[el.ref.page] = (str(el.ref), rd_rows[0]["id"], rd_rows[-1]["id"], len(rd_rows))

        except Exception:          # noqa: BLE001
            pass
        if is_table:
            try:
                from .element import dropped_unsaid
                lost = dropped_unsaid(el, st)
            except Exception:          # noqa: BLE001
                lost = {}
            if lost:
                cmds = []
                for s in lost["spans"]:
                    to = (f" --to {s['cols'][-1]}" if len(s["cols"]) > 1 else "") + (f" --down {s['down'][-1]}" if s.get("down") else "")
                    cmds.append(f"dig-a span {ref}/{s['row']}/{s['cols'][0]}{to} --seen \"{(s.get('seen') or 'what is printed').replace(chr(34), chr(39))}\"")
                cmds += [f"dig-a role {ref}/{r['row']} --as {r['role']}{' --wide' if r.get('wide') else ''}" for r in lost["roles"]]
                add("structure", ref, f"{len(lost['spans'])} spans and {len(lost['roles'])} line roles recorded on this table were dropped unsaid "
                    f"when a table typed again was adopted (n{lost['adopt']}, before c048), and they still fit it: "
                    + few([s["row"] + "/" + s["anchor"] for s in lost["spans"]] + [r["row"] for r in lost["roles"]]),
                    "look at each on the print, record again what still holds (pin again after: the labels are matched over a "
                    "brace's lines): " + "; ".join(cmds), cells=[s["row"] for s in lost["spans"]] + [r["row"] for r in lost["roles"]],
                    every=cmds, show_every=True)
        if is_table and not st.get("header") and not no_header_said(el):
            add("structure", ref, "no printed header recorded",
                f"dig-a structure {ref} --propose > s.txt; check it against the page, edit it; dig-a structure {ref} --apply s.txt --seen \"…\"")
        if is_table:
            lo = label_only_rows(st)
            if lo:
                add("roles", ref, f"{len(lo)} lines hold only a label (first cell) and no row role: {few(lo)}",
                    f"look at each on the print; a line printed across the table: dig-a role {ref}/ROW --as section --wide (or item, total…); "
                    f"a year over the columns: record it in the header or as a section line", cells=lo)
            wt = structure.word_totals_to_look_at(st)
            if wt:
                add("roles", ref, f"{len(wt)} lines recorded total on a 'Total' that is a kind or a name's second line on this layout, "
                    f"and no sum closes on them: {few(wt)}",
                    f"look at each on the print; the line of a kind (a country's 'Total | Pork' under its 'Beef and veal', 'Austria | "
                    f"Total' among 'Factory' lines): dig-a role {ref}/ROW --as data --reason \"…\"; a total the print sets so: keep it", cells=wt)
        if st["kind"] in ("table", "text") and st["rows"]:
            side = pin.load(el, st)
            if side is None:
                pins_by_page.setdefault(el.ref.page, []).append(f"{el.ref.element} never pinned")
            elif side["stale"]:
                pins_by_page.setdefault(el.ref.page, []).append(f"{el.ref.element} changed since pinned at v{side.get('version')}")
            elif side["outdated"]:
                pins_by_page.setdefault(el.ref.page, []).append(f"{el.ref.element} pinned by older code (pin {side.get('code', 1)}, now {pin.PIN_CODE})")
            if is_table and side is not None and not side["stale"] and not side["outdated"]:
                nobox = [c for c in side["cells"] if c.get("status") in pin.FIT_STATUSES and c.get("how") != "agent"]
                if nobox:
                    add("pins", ref, f"{len(nobox)} figures with no box of their own (the OCR found none, and none fitted to the ink): "
                        + few(f"{c['row']}/{c['col']}" for c in nobox),
                        f"look at each on the print (dig-a view {ref} --cells); draw a rough box round the figure and let dig-a fit it to "
                        f"the ink: dig-a pin {ref}/ROW/COL --box X0 Y0 X1 Y1 --fit (or --auto --fit: from its row and column)",
                        cells=[f"{c['row']}/{c['col']}" for c in nobox])
            it = ocr_item(el, st)
            if it:
                add("ocr", ref, it["what"], it["fix"], cells=it["cells"], every=it["every"])
        uncoded, sums = [], []
        for i in st["issues"].values():
            if i.get("found_by") == "check:unclaimed":
                continue
            v = (st["rows"].get(i.get("row")) or {}).get(i.get("col")) if i.get("row") and i.get("col") else None
            if i["open"] or i.get("outcome") == "misprint kept":
                if not (i.get("why") or reasons.why_of_check(i.get("found_by"))):
                    kind = "misprint" if not i["open"] else ("held" if v and "?" in str(v) else "doubt")
                    uncoded.append(f"{i['id']} ({kind}{', ' + i['row'] + '/' + i['col'] if i.get('row') and i.get('col') else ''})")
            if i["open"] and (reasons.check_of(i.get("found_by")) == "sum" or explain.raised_elsewhere(i)):
                need = _sum_state(el, i, evs)
                if need:
                    sums.append((i, need))
        try:
            unc = cite.uncited(el, st)
        except Exception:          # noqa: BLE001
            unc = []
        if unc:
            add("cites", ref, f"{len(unc)} explanations name a footnote, heading or table but cite nothing: " + few(unc),
                f"read each (dig-a trace {ref}/ROW/COL); link it: dig-a cite {ref} --issue iNNN --cites fn:N (or head:\"TEXT\", ROW/COL, pN/TABLE); a note: "
                f"dig-a cite {ref} --note-n N --cites …; settled wrongly meanwhile (a 'misprint kept' a footnote explains): dig-a confirm {ref} --issue iNNN "
                f"--resettle --outcome \"not an error\" --why false-alarm --evidence footnote --cites fn:N --seen \"…\" --note \"why\"", cells=unc)
        if uncoded:
            add("reasons", ref, f"{len(uncoded)} doubts, held digits or misprints with no reason code: " + few(uncoded),
                f"dig-a reasons {ref} --issue iNNN --why CODE --evidence CODE (codes: dig-a reasons)", cells=[u.split()[0] for u in uncoded],
                every=uncoded)
        if sums:
            say = {"untried": "dig-a never tried to explain it", "proposed": "dig-a proposes an explanation nobody has looked at",
                   "unexplained": "nothing dig-a tried explains it and no agent looked since"}
            said_sums = [f"{i['id']} {i.get('row') or ''}/{i.get('col') or ''}: {say[n]}"
                         + (f" ({(i.get('detail') or {}).get('said', '')})" if n != "untried" else "") for i, n in sums]
            clip = lambda t: t if len(t) <= 240 else t[:240] + "…)"
            add("sums", ref, f"{len(sums)} open sum doubts: " + few([clip(x) for x in said_sums], 6, "; "),
                f"dig-a check {ref} (tries misread look-alike digits 3/8 1/4 0/9, a line counted twice or left out; a doubt raised by an agent "
                f"or a script: dig-a explain-sums {slug} --write tries it on the sum it is about); look at the total and its lines "
                f"close up (dig-a view {ref}/ROW); a misread: dig-a fix {ref}/ROW/COL --to … --expect … --seen \"…\" --reason \"…\"; printed so: "
                f"dig-a confirm {ref} --issue iNNN --outcome \"misprint kept\" --why sum-off --evidence close-look --seen \"what is printed\" "
                f"--note \"…\"; explained by a footnote or heading: --outcome \"not an error\" --why false-alarm --evidence footnote --cites fn:N; "
                f"still open: dig-a decide {ref} --issue iNNN --decision \"what you tried\"",
                cells=[i["id"] for i, _ in sums], every=said_sums, clipped=any(clip(x) != x for x in said_sums))
        if is_table:
            try:
                sc = checks.stray_cells(st, numfmt.of(slug))
            except Exception:          # noqa: BLE001
                sc = []
            raised_f = {(i.get("row"), i.get("col")) for i in st["issues"].values() if i.get("found_by") == "check:figure"}
            sc = [x for x in sc if (x["row"], x["col"]) not in raised_f]
            if sc:
                add("figures", ref, f"{len(sc)} cells of figure columns are not figures as this book prints them (a stray character for a "
                    "digit), counted as nothing by every sum: " + few([f"{x['row']}/{x['col']} '{x['text']}'" for x in sc]),
                    f"dig-a check {ref} raises a doubt on each, with the figure it most likely reads and whether a sum closes with it; look "
                    f"at the print (dig-a view {ref}/ROW/COL); a misread: dig-a fix {ref}/ROW/COL --to … --expect … --seen \"…\" --reason "
                    f"\"…\"; printed so: dig-a confirm {ref} --issue iNNN --outcome \"misprint kept\" --why not-figure --evidence close-look "
                    f"--seen \"…\"", cells=[f"{x['row']}/{x['col']}" for x in sc])
        if is_table:
            try:
                from . import slips as _Sl
                runs = _Sl.of_element(el, st, others=False)
            except Exception:          # noqa: BLE001
                runs = []
            have = {(i.get("detail") or {}).get("key") for i in st["issues"].values() if i.get("found_by") == "check:slip"}
            runs = [r for r in runs if r["key"] not in have]
            if runs:
                said_sl = [f"{r['rows'][0]}..{r['rows'][-1]} ({', '.join(r['cols'][:3])}) {r['shift']:+d} line(s), {r['n']} figures" for r in runs]
                add("slips", ref, f"{len(runs)} runs of figures printed a line or more off the lines the table has them on: " + few(said_sl, 4, "; "),
                    f"dig-a check {ref} raises each as one doubt with what shows it (dig-a slips {ref} lists the lines and what the page "
                    f"prints on each). Check the print on a line of the run first: the reader slipped, move its figures back (dig-a slips {ref} "
                    f"--move iNNN --crop \"DPI: rNNN/col=FIG\"), or reread in bands "
                    f"(dig-a reread {ref} --bands 12), never type the table. Printed so (a column set a line low): dig-a confirm {ref} "
                    f"--issue iNNN --outcome \"not an error\" --why slipped-lines --evidence close-look --seen \"…\"",
                    cells=[r["key"] for r in runs], every=said_sl)
            try:
                diag = {i["id"] for i in st["issues"].values() if str(i.get("found_by", "")).endswith(":slip")}
                late = []
                for e in el.events():
                    if e["event"] != "adopt" or e.get("answers") or not e.get("replaces"):
                        continue
                    old = el.reading(e["replaces"])
                    if old.get("kind") != "table" or old["method"].get("reader") == "import":
                        continue
                    old_runs = _Sl.of_element(el, st, reading=e["replaces"])
                    if old_runs and not diag:
                        spans = "; ".join("%s..%s %+d" % (r["rows"][0], r["rows"][-1], r["shift"]) for r in old_runs[:3])
                        late.append(f"{e['replaces']} ({spans})")
                if late:
                    add("slips", ref, f"the reading was replaced with no diagnosis recorded, and the page shows the replaced reading slipped: "
                        + few(late, 3, "; "),
                        f"record what was wrong as fields (dig-a slips {ref} --reading RID shows it; dig-a diagnose {ref} --kind KIND --rows … "
                        f"--cols … --from-reading RID, the replaced reading, checked to differ from the table there), then check the table's cells there with "
                        f"dig-a crossread {ref}/rNNN", cells=late)
            except Exception:          # noqa: BLE001
                pass
        if is_table:
            try:
                bc = checks.brace_cells(st, numfmt.of(slug))
            except Exception:          # noqa: BLE001
                bc = []
            raised_b = {(i.get("row"), i.get("col")) for i in st["issues"].values() if i.get("found_by") == "check:brace"}
            bc = [x for x in bc if (x["row"], x["col"]) not in raised_b]
            try:
                gl = structure.labels_to_look_at(st) if gathers_on(slug) else []
            except Exception:          # noqa: BLE001
                gl = []
            if gl:
                add("gathers", ref, f"{len(gl)} labels to look at where they are printed: "
                    + few([f"{x['row']}..{x['last']} '{x['text']}' " + ("recorded in the margin" if x["kind"] == "margin" else
                                                                         f"in {x['col']}, beside {x['next']} on each of its lines") for x in gl]),
                    f"look at the print (dig-a view {ref}/ROW): a label standing inside a column beside its sub-labels is that column's, "
                    f"at a level of its own: dig-a brace {ref}/rFIRST --through rLAST --out-of COL --in NEXT --mark brace:NEXT:right --seen \"…\" "
                    f"(a label recorded in the margin that stands inside the table's first column: --label \"…\" --in COL); one left of the "
                    f"table's outer rule stays --margin. The marks themselves: --mark KIND:COLUMN:SIDE on each gather (dig-a brace --help)",
                    cells=[f"{x['row']}/{x['col'] or 'margin'}" for x in gl])
            try:
                lb = unboxed_labels(el, st) if gathers_on(slug) else []
            except Exception:          # noqa: BLE001
                lb = []
            if lb:
                add("gathers", ref, f"{len(lb)} labels held by a gather with no place on the page: " + few([f"{l['gather']} '{l['text']}'" for l in lb]),
                    f"dig-a pin {ref} places them from the page's words; where it cannot, give each its box or say why: dig-a pin {ref} "
                    f"--from-file FILE with {{\"label\": \"rFIRST..rLAST\", \"box\": [x0, y0, x1, y1]}} or {{\"label\": …, \"why\": \"…\"}}",
                    cells=[f"{l['row']}/{pin.LABEL_KEY}{l['gather']}" for l in lb])
            try:
                lf = structure.lone_figures(st) if gathers_on(slug) else []
            except Exception:          # noqa: BLE001
                lf = []
            if lf:
                add("once", ref, f"{len(lf)} figures stored on one line of a brace's lines, the only one in their column there: "
                    + few([f"{x['row']}/{x['col']} '{x['value']}' in {x['rows'][0]}..{x['rows'][-1]}" for x in lf]),
                    f"look at the print (dig-a view {ref}/ROW): a figure the print sets once beside the lines (at a brace's point, between "
                    f"two lines) is held for them where it is stored: dig-a structure {ref} --propose lists each as a 'figure' line to "
                    f"check and uncomment (the lines the brace encloses; 'of' the lines it is taken over where not those: a total line, "
                    f"the totals of several goods), then dig-a structure {ref} --apply FILE --seen \"…\"; one at a time: dig-a brace "
                    f"{ref}/rFIRST --through rLAST --figure ROW/COL [--of ROWS] --seen \"…\"",
                    ask="once", cells=[f"{x['row']}/{x['col']}" for x in lf])
            try:
                gx = structure.groups(st, numfmt.of(slug)) if gathers_on(slug) else []
            except Exception:          # noqa: BLE001
                gx = []
            gp = structure.open_of(gx)
            sb = short_before(st, gx)
            if sb:
                what, fix, cells = short_said(ref, sb)
                add("groups", ref, what, fix + "; or, the totals being the enclosing label's, say so", ask="shortened", cells=cells)
            gc = [x for x in gx if x.get("crosses")]
            if gc:
                add("groups", ref, f"{len(gc)} labels printed once for several lines whose recorded lines cut through another's: "
                    + few([f"{x['gather']} '{x['points'][0]['text']}' ({x['crosses']})" for x in gc]),
                    f"look at the print (dig-a view {ref}/ROW): where a brace or a label's span was recorded over the wrong lines, record "
                    f"it again over the lines the print shows (dig-a structure {ref} lists them; dig-a brace {ref}/rFIRST --through rLAST "
                    f"--clear, then again; a span: dig-a span … --down); then dig-a applies {ref} proposes what they apply to",
                    ask="groups", cells=[f"{x['printed'][0]}/{x['points'][0]['col'] or 'margin'}" for x in gc])
            if gp:
                add("groups", ref, f"{len(gp)} labels printed once for several lines with lines after them printed for them, not said: "
                    + few([f"{x['gather']} '{x['points'][0]['text']}' through {x['proposed'][-1]}" for x in gp]),
                    f"dig-a applies {ref} lists each with what the page gives (the lines after it that print nothing in its column, the "
                    f"figures held for its lines and taken over them, which sum its lines); look at the print (dig-a view {ref}/ROW) and record "
                    f"what it applies to: dig-a applies {ref} --accept all --seen \"…\" where every proposal holds, else --gather rFIRST..rLAST "
                    f"--through ROW (its own last line where it applies to its own lines alone)",
                    cells=[f"{x['printed'][0]}/{x['points'][0]['col'] or 'margin'}" for x in gp])
            if bc:
                add("braces", ref, f"{len(bc)} cells a brace was read into, or lines that lost the label beside their brace: "
                    + few([f"{x['row']}/{x['col']} '{x['text']}' ({x['kind']})" for x in bc]),
                    f"dig-a check {ref} raises a doubt on each; look at the print (dig-a view {ref}/ROW); write each line the brace encloses "
                    f"with the label beside it, whole and without the brace (dig-a fix {ref}/ROW/COL --to \"Indes hollandaises\" --seen "
                    f"\"Indes {{ anglaises / hollandaises\" --reason \"a brace gives each line its label\"), and keep the group (dig-a brace "
                    f"{ref}/rFIRST --through rLAST --label \"…\" --seen \"…\"); a figure beside a brace: written once on the first line and "
                    f"recorded as printed for those lines (dig-a span {ref}/rFIRST/COL --down rLAST --seen \"…\")",
                    cells=[f"{x['row']}/{x['col']}" for x in bc])
        if is_table:
            _legend_items(add, el, st, ref)
            _key_items(add, el, st, ref)
        if is_table:
            try:
                ty = _typed.unanswered(el, st)
            except Exception:          # noqa: BLE001
                ty = []
            if ty:
                add("typed", ref, f"{len(ty)} figures typed by an agent where the vision model read another, nothing recorded of what is "
                    "printed: " + few([_typed.say(x) for x in ty], 6, "; "),
                    f"the readers first, on a crop of each: dig-a typed {ref} --crossread (both families read the typed figure: recorded as "
                    "a note of what they read, no check against the print; else a doubt check:typed with what they read). "
                    f"Where the readers still disagree, look at the print (dig-a view {ref}/ROW/COL): as typed, dig-a confirm "
                    f"{ref}/ROW/COL --seen \"what is printed\" (--issue iNNN when a doubt is open); otherwise dig-a fix {ref}/ROW/COL --to … "
                    f"--expect … --seen \"…\" --reason \"…\"; cannot tell: dig-a decide",
                    cells=[f"{x['row']}/{x['col']}" for x in ty], every=[_typed.say(x) for x in ty])
        lf = left_items(el, st)
        if lf:
            add("left", ref, f"{len(lf)} doubts left for a person that the agent's own decision settles: "
                + few((f"{x['issue']} {x['cell']} ({'misprint or rounding read as printed' if x['kind'] == 'slip' else 'a sum said to close, no claim'})"
                       for x in lf), 8, "; "),
                f"look at each again on the print (dig-a view {ref}/ROW/COL; dig-a trace {ref}/ROW/COL), never in bulk. A slip you see printed "
                f"so: dig-a confirm {ref} --issue iNNN --outcome \"misprint kept\" (rounding: \"not an error\") --why … --evidence close-look "
                f"--seen \"what you see printed\" --note \"…\". A value a sum proves: name the sum and let dig-a check it: dig-a decide "
                f"{ref}/ROW/COL --issue iNNN --decision \"…\" --use VALUE --settled-by sum:TOTAL=PART+PART+… --why … --evidence column-sum "
                f"(docs/review.md). If the print does not settle it after all, say so in the decision and it stays for a person",
                cells=[x["issue"] for x in lf], show_every=True, every=[f"{x['issue']} {x['cell']} [{x['kind']}] {x['said']}: {x['command']}" for x in lf])
    for pg, names in unbuilt(slug, pairs).items():
        add("build", f"{slug}/p{pg}", build_unread(names),
            f"Yours to work out for this page, looking at it (dig-a view {slug}/p{pg}). The outcome asked: the page as a reader takes it in: "
            f"its parts in reading order, with the page's own nesting if it has any (columns, articles, a boxed note, a table with its notes; "
            f"a plain page has none), each recorded part in its place, and whatever is printed that no part holds (running text, headings) "
            f"as blocks. Tools, to use as the page needs, as many times as it needs: {build_read_command(slug, pg)} [--box …] "
            f"[--hint \"…\"] (a vision reading of the page's build: the model is told the page's parts and says which block is which); "
            f"dig-a see {slug}/p{pg} --ask \"…\" (any question to the vision model, nothing stored); dig-a block REF/bNNN --part NAME / "
            f"--in \"group\" (say it yourself: your word stands over the reading's). Compare a reading with the page before adopting it. "
            f"The record of the print is the parts: a text read line by line keeps the printed lines, their words as printed (a word broken "
            f"at a line's end, leaders, dashes) and their boxes; a blocks reading is the vision model's reading of the build (lines joined "
            f"into paragraphs, its own punctuation, its own boxes). Where a block holds what a part already holds, say the block is that part "
            f"or those lines of it (dig-a block REF/bNNN --part cL/r001-r004) and keep the part; before retiring any part, see what would go "
            f"with it (dig-a retire REF --dry-run). What adopting a build makes is new work, held to today's hand-in: the page's text "
            f"element gets a name (dig-a name), is part of an item (dig-a part), and its boxes are looked at (dig-a pin REF --reviewed); "
            f"say its groups or that it is one run (dig-a block … --in); a part printed in several places is placed line by line. "
            f"Then dig-a pin {slug}/p{pg}", cells=names)
    for tref, tb in sorted(tables_unheld.items()):
        add("build", tref, f"{len(tb)} table{'s' if len(tb) > 1 else ''} the page prints that no part holds: "
            + "; ".join(f"{r} ({w or 'a table'})" for r, _, w in tb) + ". The reading marks where each stands; its figures are held nowhere",
            f"look at the page (dig-a view {tref}/ROW). If it is one of the page's recorded tables, say so (dig-a block {tref}/ROW --part tNN). "
            f"If nobody extracted it, extract it as the book's method reads a table (its region: "
            + "; ".join(f"{r} {' '.join(str(round(v)) for v in b)}" for r, b, _ in tb if b)
            + f" permille), name it, and then say the block is it (dig-a block … --part NAME). A list set as running text with leaders is a table too",
            cells=[r for r, _, _ in tb])
    for tref, bad in sorted(joins_by_text.items()):
        add("structure", tref, f"{len(bad)} place{'s' if len(bad) > 1 else ''} where the print ends a line on a hyphen and the text has a space there: "
            + few((f"{r} '{j['text']}' (printed '{j['printed']}' at the line's end)" for r, j in bad), 6, "; ")
            + ". Is each right as it stands?",
            f"look at each on the page (dig-a view {tref}/ROW). Three things it can be: a word the printer broke, which is one word "
            f"('follows'); a word with its own hyphen, which keeps it with no space ('grain-crops'); a hyphen that stands for a part left "
            f"out, which is right as it is ('land- en tuinbouw', 'pre- and post-war'). Correct only the first two: dig-a fix {tref}/ROW/text "
            f"\"…the whole block as it should read…\" --seen \"what is printed\"", cells=[r for r, _ in bad], ask="line-end",
            fact=[f"{r}:{j['text']}" for r, j in bad])
    for tref, (pv, hy, as_blocks) in sorted(old_dashes.items()):
        rs = sorted({r for r, _ in hy})
        add("build", tref, f"{'the page' + chr(39) + 's blocks were' if as_blocks else 'this text was'} read before running text was written with the print's own characters (reading prompt "
            f"{pv or 'older'}; the rules for a table's cells were given for text too): {len(hy)} place{'s' if len(hy) > 1 else ''} where a "
            f"lone hyphen stands as a dash would: " + few((f"{r} '{w}'" for r, w in hy), 6, "; ")
            + f". Leader dots may be shortened or dropped in the same {'blocks' if as_blocks else 'lines'} (nothing to compare them with but the page)",
            f"look at the page (dig-a view {tref}/ROW; a part read line by line on the page holds the print's own characters). Where the "
            f"print has a dash (— or –) or leader dots, correct it: dig-a fix {tref}/ROW/text \"…the whole {'block' if as_blocks else 'line'} as printed…\" "
            f"--seen \"what is printed\"; or read it again (dig-a reread {tref}{' --blocks' if as_blocks else ''}) and keep the better reading. A hyphen the "
            f"print has stays", cells=rs, ask="dash-as-hyphen", fact=[f"{r}:{w}" for r, w in hy])
    for pg, (tref, first, last, n) in sorted(flat_pages.items()):
        add("build", f"{slug}/p{pg}", f"is this page really one flat run? Its reading gives {n} blocks one after the other with no groups, and "
            "nobody has looked at whether that is how the page is built",
            f"look at the page (dig-a view {slug}/p{pg}). If it is printed in columns, or has articles, a boxed part, a table with its notes: say "
            f"the groups (dig-a block {tref}/bNNN --in \"left column\" --through bNNN, once per group; groups inside groups joined by '>'), or "
            f"read it again with a hint of what you see (dig-a reread {tref} --blocks --hint \"…\") and keep the better reading. If it is one "
            f"plain run, say so: dig-a block {tref}/{first} --in - --through {last} --reason \"one run: no columns or groups on this page\"")
    for pg, (tref, named) in sorted(page_reading.items()):
        try:
            from . import viewer as _V, witness as _Wn
            from .element import Element as _El
            tel = _El(lib.Ref.parse(tref))
            tst = tel.state()
            whole_parts = {(b_.get("part")) for b_ in __import__("diga.paras", fromlist=["blocks"]).blocks(tel, tst) if b_.get("part") and not b_.get("part_rows")}
            for pref in sorted(whole_parts):
                pel = _El(lib.Ref.parse(pref))
                pst = pel.state()
                if pst.get("kind") != "text" and not (pst.get("kind") == "table" and pin.text_like(pel, pst)):
                    continue
                rb: dict = {}
                for u in _Wn._units(pel, pst):
                    for b_ in u["boxes"]:
                        rb.setdefault(u["row"], []).append(b_)
                hulls = {r: [min(x[0] for x in bs), min(x[1] for x in bs), max(x[2] for x in bs), max(x[3] for x in bs)] for r, bs in rb.items()}
                places = _V.regions(list(hulls.values()), gap=30.0) if len(hulls) > 1 else []
                if len(places) > 1:
                    where, groups = [], []
                    for pl in places:
                        rs = [r for r, h in hulls.items() if pl[0] - 1 <= (h[0] + h[2]) / 2 <= pl[2] + 1 and pl[1] - 1 <= (h[1] + h[3]) / 2 <= pl[3] + 1]
                        where.append(f"{rs[0]}{'-' + rs[-1] if len(rs) > 1 else ''} at y {round(pl[1])}-{round(pl[3])}")
                        groups.append(" ".join(rs))
                    add("build", f"{slug}/p{pg}", f"{pref.split('/')[-1]} is printed in {len(places)} separate places ({'; '.join(where)}) and the page's "
                        "build places it once, as one thing",
                        f"look at the page (dig-a view {slug}/p{pg}). If its lines belong to different places of the page (the note under each of "
                        f"two tables, the title over each), say which lines stand where: dig-a block {tref}/bNNN --part {pref.split('/')[-1]}/r001 "
                        f"(or a run: /r002-r004), one block for each place. Where the reading gave no block for a place, add one yourself: "
                        f"dig-a block {tref} --add --after bNNN --part {pref.split('/')[-1]}/r002 [--in \"group\"]. If it is one thing printed around something else, leave it",
                        cells=[pref.split("/")[-1]], ask="places", fact=[pref] + groups)
        except Exception:          # noqa: BLE001
            pass
    for pg, (tref, named) in sorted(page_reading.items()):
        try:
            from . import blocks as _Bu
            from .element import Element as _Elu
            tel = _Elu(lib.Ref.parse(tref))
            tst = tel.state()
            for u in _Bu.unplaced_lines(tst, tel.reading(tst["base"])):
                pn = u["part"].split("/")[-1]
                spec = _Bu.rows_spec(u["rows"])
                add("build", f"{slug}/p{pg}", f"{len(u['rows'])} line{'s' if len(u['rows']) > 1 else ''} of {pn} ({spec}) stand nowhere in the "
                    f"page's build: its blocks name other lines of {pn} one by one, and none names {'these' if len(u['rows']) > 1 else 'this one'}",
                    f"look at the page (dig-a view {slug}/p{pg}; dig-a show {u['part']} --lines). Where each line is printed, say so: with the "
                    f"block it is printed with (dig-a block {tref}/{u['after'] or 'bNNN'} --part {pn}/ROWS, every line of that block), or as a "
                    f"block of its own (dig-a block {tref} --add {'--after ' + u['after'] if u['after'] else '[--after bNNN: none puts it first]'} "
                    f"--part {pn}/{spec} [--in \"group\"])",
                    cells=u["rows"], ask="unplaced-lines", fact=[u["part"]] + u["rows"])
        except Exception:          # noqa: BLE001
            pass
    for pg, (tref, named) in sorted(page_reading.items()):
        try:
            from . import blocks as _Bf, paras as _Pf
            from .element import Element as _Elf
            tel = _Elf(lib.Ref.parse(tref))
            tst = tel.state()
            bl = _Pf.blocks(tel, tst)
            short = lambda p: (p or "").split("/", 3)[-1] if p else "no part"
            pf = _Bf.place_faults(tel, tst, bl)
            if pf:
                add("build", f"{slug}/p{pg}", f"{len(pf)} pair{'s' if len(pf) > 1 else ''} of blocks of the build stand on the same print: "
                    + "; ".join([f"{x['a']} ({short(x['a_part'])}, at {' '.join(str(round(v)) for v in x['a_box'])}) and {x['b']} "
                                f"({short(x['b_part'])}, at {' '.join(str(round(v)) for v in x['b_box'])}) "
                                + (f"share {round(100 * x['share'])}%" if not x.get("line") else
                                   f"(a line placed at {' '.join(str(round(v)) for v in x['line'])} stands on the part's print)")
                                for x in pf][:6]) + (f" … and {len(pf) - 6} more" if len(pf) > 6 else "")
                    + ". A block that is a part stands where that part's own cells or lines are; a block that is no part, where the reading "
                      "or the line placer put it",
                    f"look (dig-a view {slug}/p{pg} --cells; dig-a view REF --cells for each part). Usually one of the two is placed on the "
                    f"other's print (a table's head traced onto the table above, a line boxed across both columns, a note boxed over the "
                    f"page): put that part's boxes where it is printed (dig-a pin REF/ROW/COL --box …, or --from-file), or, for a block that "
                    f"is no part, box it (dig-a pin {tref} --from-file with row bNNN col text). If both stand where they are printed (a title "
                    f"printed inside another part's rules), it stays", ask="block-place",
                    fact=[f"{x['a']}:{short(x['a_part'])}~{x['b']}:{short(x['b_part'])}" for x in pf],
                    cells=[f"{x['a']}~{x['b']}" for x in pf])
            pd = _Pf.part_disagrees(bl)
            if pd:
                add("build", f"{slug}/p{pg}", f"{len(pd)} block{'s' if len(pd) > 1 else ''} of the build and the part's lines {'they name' if len(pd) > 1 else 'it names'} "
                    "read otherwise (other letters or figures, not only dashes or spacing); the page shows the part's: "
                    + "; ".join([f"{x['block']} = {short(x['part'])}/{'-'.join([x['rows'][0], x['rows'][-1]] if len(x['rows']) > 1 else x['rows'])}: "
                                f"read '{x['read']}', part '{x['part_says']}'" for x in pd][:6]) + (f" … and {len(pd) - 6} more" if len(pd) > 6 else ""),
                    f"look at the print where they differ (dig-a view {pd[0]['part']}/ROW). If the part's line is wrong: "
                    f"dig-a fix PART/ROW/text \"…the line as printed…\" --expect \"…\" --seen \"what is printed\". If the part is right, say so "
                    f"with what is printed (the reading's block is not shown)", ask="part-differs",
                    fact=[f"{x['block']}:{x['part']}:{x['read_all']}~{x['part_all']}" for x in pd],
                    cells=[x["block"] for x in pd])
            sa = _Pf.lines_set_apart(tel, tst, bl)
            if sa:
                add("build", f"{slug}/p{pg}", f"{len(sa)} line{'s' if len(sa) > 1 else ''} the print sets apart (centred, short, in from the "
                    f"margin) inside a block the build calls one {'paragraph'}: "
                    + few((f"{x['block']} ({short(x['part'])}) line {x['row']} '{x['text'][:40]}'" for x in sa), 8, "; "),
                    f"look (dig-a view {slug}/p{pg}). A heading or a displayed line inside the block is a block of its own: split the block "
                    f"(dig-a block {tref}/bNNN --part PART/rNNN-rNNN for the lines before it, dig-a block {tref} --add --after bNNN --part "
                    f"PART/rNNN --as heading for it, and one more for the lines after), or read the page again with a hint. If it is "
                    f"running text set so (a short line of a verse, a sum set in the middle), it stays", ask="set-apart",
                    fact=[f"{x['block']}:{short(x['part'])}:{x['row']}:{x['text']}" for x in sa],
                    cells=[f"{x['block']}/{x['row']}" for x in sa])
        except Exception:          # noqa: BLE001
            pass
    for pg, (tref, named) in sorted(page_reading.items()):
        loose = [r for r in parts_by_page.get(pg, []) if r not in named]
        if loose:
            add("build", f"{slug}/p{pg}", f"the page's reading ({tref.split('/')[-1]}) does not say where {len(loose)} of its tables or figures stand "
                f"({', '.join(r.split('/')[-1] for r in loose)}): they hang beside the page's build, not in it",
                f"look at the page (dig-a view {slug}/p{pg}; dig-a show {tref}). Yours to choose: read the page again (dig-a reread {tref} --blocks "
                f"[--hint \"…\"]; the model is told the page's tables by name and says which block is which; answers differ, so a second ask "
                f"often does it), or say it yourself: dig-a block {tref}/bNNN --part tNN [--in \"group\"]. Also judge the page's build as read: "
                f"if you see columns, articles or boxed parts and the reading gives one flat run, read again with a hint or say the groups "
                f"(dig-a block … --in \"left column\" --through bNNN)", cells=[r.split("/")[-1] for r in loose])
    for pg, what in sorted(pins_by_page.items()):
        els = [w.split()[0] for w in what]
        add("pins", f"{slug}/p{pg}", "; ".join(what), f"dig-a pin {slug}/p{pg} --by NAME (every element on the page: tables, and heads, notes and "
            f"footnotes line by line; one element: " + ", ".join(f"dig-a pin {slug}/p{pg}/{e}" for e in els)
            + f"); the page is OCRed first if it has no word boxes", mechanical=True, cells=els)
    try:
        from . import covnotes
        unc = covnotes.unstructured(slug, pages)
    except Exception:          # noqa: BLE001
        unc = []
    if unc:
        add("coverage", ", ".join(sorted({n["ref"] for n in unc}))[:200], f"{len(unc)} footnotes define an area or a date of change and have no coverage note: "
            + few((f"p{n['page']} ({n['mark']}) {n['text'][:80]}" for n in unc), 5, "; "),
            f"read each; record what it includes or excludes and from/to when, on the rows it marks: dig-a coverage-note {slug}/pN/footnotes/rNNN --add "
            f"--includes … --excludes … --from YEAR --applies-to {slug}/pN/TABLE/rNNN --seen \"the words printed\" (or --says \"…\" when it is not an "
            f"inclusion); one that defines no area: dig-a coverage-note … --add --says \"defines no area: …\" --seen \"…\" (docs/queries.md)",
            cells=[f"{n['ref']}/{n['row']}" for n in unc])
    from . import printrefs
    for el in live:
        try:
            st_ = el.state()
            if st_.get("kind") != "table" or cite.FN_EL.match(el.ref.element or ""):
                continue
            from . import viewer as _Vw
            mv = _Vw._marks_view(el, st_, el.keys(st_))
            guess: dict = {}
            for k_, links in (mv.get("footnotes") or {}).items():
                for x in links:
                    if x.get("missing"):
                        continue
                    if (x.get("among") or 0) > 1:
                        guess.setdefault(f"({x['mark']}) is printed {x['among']} times among the notes at {str(x.get('ref')).split('/', 1)[-1]}; "
                                         f"the first ({x.get('row')}) was taken", []).append(k_.replace("|", "/"))
                    elif x.get("via") == "near":
                        guess.setdefault(f"({x['mark']}) was taken to be the nearest note with that mark ({str(x.get('ref')).split('/', 1)[-1]}/{x.get('row')}, "
                                         f"pdf {x.get('page')}); nothing says it is this table's", []).append(k_.replace("|", "/"))
            if guess:
                add("refs", str(el.ref), f"{sum(len(v) for v in guess.values())} footnote marks lead to a note by the tool's guess: " + "; ".join(
                        f"{w} [{', '.join(c)}]" for w, c in list(guess.items())),
                    f"look where this table's notes are printed: under it, at the end of the table on a later page, at the end of the chapter "
                    f"(a table that goes on over pages usually has them where it ends; another table's notes on the same page are not its "
                    f"own). Then say it: dig-a refs {el.ref} --add --kind note --to pN/footnotes[/rNNN] --why \"…\" (for one mark: --mark; for "
                    f"one cell: on REF/ROW/COL); where the notes part holds several tables' notes, place its lines in the page's build "
                    f"(dig-a block … --part footnotes/r011-r024 --in \"the table's group\") so each table has its own",
                    cells=sorted({c for v in guess.values() for c in v}))
        except Exception:          # noqa: BLE001
            pass
    for el in live:
        twice = printrefs.key_in_text(el)
        if twice:
            add("refs", str(el.ref), f"{len(twice)} cells hold their footnote key twice, set aside and again in the text",
                printrefs.key_in_text_fix(el, twice), cells=[f"{g['row']}/{g['col']} '{g['value']}' key '{g['key']}'" for g in twice])
        for m in printrefs.problems([el], key_text=False):
            refs = [r for r in printrefs.references(el) if r["status"] not in printrefs.OK]
            add("refs", str(el.ref), m.split(". ", 1)[0][:300],
                f"dig-a refs {el.ref} --open lists them; find each target in the book (notes: the end of the table, the foot of its last "
                f"page, a notes page of the section; dig-a page, dig-a view, dig-a find); extract a note or key there when it is not "
                f"(record the reference first: dig-a refs {el.ref} --add --kind note --to pN/footnotes), else link the page; "
                f"none printed: --none not-printed --looked \"…\" --why \"…\"",
                cells=[f"{r.get('row') or ''}/{r.get('col') or ''} ({r.get('mark') or r.get('text')})" for r in refs])
            break
    pic, plc = picture_items(slug, pages), placement_items(slug, pages, unit)
    if pic:
        add("pictures", ", ".join(sorted({x.split(": ")[0] for x in pic}))[:200], f"{len(pic)} pictures with no record or a box that does not fit: "
            + few(pic, 4, "; "),
            f"look at each (dig-a view REF --cells; dig-a pictures {slug} --page N --check) and box it where its ink is: dig-a pin REF "
            f"--from-file FILE with \"figures\" for the cell, in order", cells=pic)
    if plc:
        add("placement", ", ".join(sorted({x.split(": ")[0] for x in plc}))[:200], f"{len(plc)} placement faults: " + few(plc, 4, "; "),
            "box or re-box them any way you like (dig-a pin REF --from-file FILE; a null box with \"why\" where nothing can be boxed), look "
            "(dig-a view REF --cells) and record it (dig-a pin REF --reviewed \"what you looked at\")", cells=plc)
    for ref_, hs in header_part_items(slug, pages):
        add("placement", ref_, f"{len(hs)} head cell{'s' if len(hs) > 1 else ''} boxed on part of their print: " + few((h["said"] for h in hs), 6, "; "),
            f"look (dig-a view {ref_}/header/KEY for one, dig-a view {ref_} --cells for the whole head). Box each where it is printed, all its lines and letters: dig-a pin {ref_}/header/KEY --box X0 Y0 X1 Y1 "
            f"(KEY as above), or repin the page (dig-a pin {slug}/p{ref_.split('/')[1][1:]}: the head placer now grows a head to its ink). "
            f"A right box: \"confirmed\": \"why\" in a dig-a pin --from-file entry with \"row\": \"header\"", ask="head-part",
            fact=[f"{h['key']}:{h['text']}" for h in hs], cells=[f"header/{h['key']}" for h in hs])
    for it in held_items(slug, pages, answered, stays):
        add(**it)
    if names_missing:
        add("names", few(names_missing, 6), f"{len(names_missing)} elements with no name",
            "dig-a name REF --printed \"Table 57C · title as printed\" or --ours \"…\" (docs/names.md)", cells=names_missing)
    from . import items as I
    no_item = [p.split(" ", 1)[0] for p in I.problems(live)]
    if no_item:
        add("items", few(no_item, 6), f"{len(no_item)} elements part of no item (entry, article, table, section, page furniture)",
            f"decide from the print what things your pages hold (the map may have them: dig-a map {slug}); dig-a map-add {slug} --kind KIND "
            f"--title \"…\" --pdf-pages N … [--parent mNNN] --basis \"…\" once per new item, then dig-a part REF --of mNNN --as ROLE for each element",
            cells=no_item)
    for it in waits_items(slug, pages):
        add(**it)
    for it in settle_items(slug, pages):
        add(**it)
    for it in same_items(slug, pages):
        add(**it)
    for it in print_items(slug, pages):
        add(**it)
    for it in gap_items(slug, pages):
        add(**it)
    for it in glyph_items(slug, pages):
        add(**it)
    for it in facts_items(slug, pages):
        add(**it)
    return items, stays


def waits_items(slug: str, pages, ctx: dict | None = None) -> list[dict]:
    from . import waits as W
    ctx = {} if ctx is None else ctx
    out = []
    due: dict = {}
    for w in W.waiting(slug, pages, ctx):
        if w["due"]:
            due.setdefault(w["ref"], []).append(w)
    for ref, ws in sorted(due.items()):
        said = [f"{w['issue']} {w['row'] or ''}/{w['col'] or ''} waits on {w['place'].split('/', 1)[1] if w['place'].startswith(slug + '/') else w['place']}"
                + (f" ({w['what']})" if w.get("what") else "") + f": read {str(w['read_at'])[:10]} ({w['how']})" for w in ws]
        out.append(dict(kind="waits", where=ref, what=f"{len(ws)} doubts wait on print elsewhere that is read now: " + few(said, 4, "; "),
                        fix=f"look there now (dig-a show {slug}/pN/PART; dig-a trace {ref}/ROW/COL). It settles the doubt: dig-a decide "
                            f"{ref}/ROW/COL --issue iNNN --decision \"…\" --use VALUE --settled-by same:pN/PART/ROW/COL (or sum:…, other "
                            f"parts' cells as pN/PART/ROW/COL), or cite it (--cites pN/PART/ROW/COL) and settle. It does not: decide again "
                            f"saying what it shows there (dig-a decide {ref}/ROW/COL --issue iNNN --decision \"…\" --cites pN/PART), and it "
                            "stays for a person", cells=[w["issue"] for w in ws], every=said, show_every=True))
    by_el: dict = {}
    for s in W.said(slug, pages):
        by_el.setdefault(s["ref"], []).append(s)
    def map_hint(s) -> str:
        try:
            r = lib.Ref.parse(s["ref"])
            r.row, r.col = s["row"], s["col"]
            es = W.map_for(slug, r, limit=2)["entries"]
        except Exception:          # noqa: BLE001
            return ""
        return ("; the map: " + ", ".join(f"{e['id']} '{str(e['title'])[:40]}' pdf {','.join(map(str, e['pages'][:3]))}"
                                          + (" (read)" if e["accepted"] else "") for e in es)) if es else ""
    for ref, ss in sorted(by_el.items()):
        said = [f"{s['issue']} {s['row'] or ''}/{s['col'] or ''}: '{s['words'][:60]}'" + (f" (names pdf {', '.join(map(str, s['pages'][:6]))})" if s["pages"] else "")
                + map_hint(s) for s in ss]
        out.append(dict(kind="waits", where=ref, what=f"{len(ss)} doubts say print elsewhere in the book would settle them and record no "
                        "place: " + few(said, 4, "; "),
                        fix=f"find the place in the book's structure first (dig-a map {slug} --for {ref}/ROW/COL: the map entries the row's "
                            f"label points at, and whether they are read; the contents; dig-a find {slug} \"…\" --whole only as a helper, its "
                            f"silence proves nothing). Read it and settle (--settled-by same:… | sum:…) or cite it; a place not read that the "
                            f"refresh cannot afford: record it, dig-a decide {ref}/ROW/COL --issue iNNN --decision \"…\" --waits-on "
                            "pN[/PART][:what it shows] (it comes back when that place is read)",
                        cells=[s["issue"] for s in ss], every=said, show_every=True, ask="said-elsewhere",
                        fact=[f"{s['issue']}:{s['text'][:200]}" for s in ss]))
    return out


def long_decisions(slug: str, pages=None) -> list[dict]:
    from . import facts
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=pages):
        for i in el.state()["issues"].values():
            t = " ".join(str(i.get("decision") or "").split())
            if (i.get("open") and len(t) > facts.MAX_TEXT and not i.get("fact")
                    and not str(i.get("decided_by") or "").startswith("dig-a")):
                out.append({"ref": str(el.ref), "issue": i["id"], "row": i.get("row"), "col": i.get("col"), "text": t, "use": i.get("use")})
    return out


def facts_items(slug: str, pages) -> list[dict]:
    by_el: dict = {}
    for d in long_decisions(slug, pages):
        by_el.setdefault(d["ref"], []).append(d)
    out = []
    for ref, ds in sorted(by_el.items()):
        said = [f"{d['issue']} {d['row'] or ''}/{d['col'] or ''} ({len(d['text'])} chars): '{d['text'][:70]}…'" for d in ds]
        out.append(dict(kind="facts", where=ref, what=f"{len(ds)} open doubts whose decision is a paragraph with no fields: " + few(said, 3, "; "),
                        fix=f"say each again as fields dig-a checks, keeping the value to use and the codes: dig-a decide {ref}/ROW/COL --issue "
                            "iNNN [--use VALUE] --relation \"r016 + r017 + r018 = r025/total_lota_o - r015 - r019..r024\" (an equation over the cells the "
                            "words name) --same CELL --crop \"DPI:what was seen\" --read \"vlm=VALUE\" --candidates \"A|B\" [--settled-by …] "
                            "[--cites …] --decision \"what no field holds, a few words\" (docs/review.md, 'A record is fields'). Only "
                            "what the words already say: no new reading",
                        cells=[d["issue"] for d in ds], every=said, show_every=True, ask="long-decision",
                        fact=[f"{d['issue']}:{d['text'][:200]}" for d in ds]))
    return out


def settle_items(slug: str, pages) -> list[dict]:
    from . import aligned
    try:
        return [dict(it, mechanical=True) for it in aligned.settle_items(slug, pages)]
    except Exception:          # noqa: BLE001
        return []


def same_items(slug: str, pages) -> list[dict]:
    from . import settles
    try:
        return list(settles.same_items(slug, pages))
    except Exception:          # noqa: BLE001
        return []


def print_items(slug: str, pages) -> list[dict]:
    from . import settles
    try:
        return list(settles.print_items(slug, pages))
    except Exception:          # noqa: BLE001
        return []


def gap_items(slug: str, pages) -> list[dict]:
    from . import aligned
    try:
        return list(aligned.gap_items(slug, pages))
    except Exception:          # noqa: BLE001
        return []


def glyph_items(slug: str, pages) -> list[dict]:
    from . import glyphs
    try:
        return list(glyphs.items(slug, pages))
    except Exception:          # noqa: BLE001
        return []


def settle_lines(slug: str, unit: dict) -> list[str]:
    out = []
    pages = set(unit.get("pages") or [])
    for it in settle_items(slug, pages) + same_items(slug, pages):
        out += [f"  {it['where']} [{it['kind']}] {x}" for x in it["every"]]
    return out


def waits_lines(slug: str, unit: dict) -> list[str]:
    out = []
    for it in waits_items(slug, set(unit.get("pages") or [])):
        out += [f"  {it['where']} {x}" for x in it["every"]]
    return out


def held_items(slug: str, pages, answered: dict | None = None, stays: list | None = None) -> list[dict]:
    from . import blank as Bl, coverage as C, harness as H, looked as Lk
    answered = Lk.answers(slug) if answered is None else answered
    stays = [] if stays is None else stays
    named = H.left_out_pages(slug)
    out = []
    said_blank = Bl.statements(slug)
    for p in sorted(set(pages) - named):
        if p in said_blank and Bl.holds(slug, p):
            continue
        try:
            r = C.page(slug, p)
        except Exception:          # noqa: BLE001
            continue
        if not r.get("available"):
            continue
        where = f"{r['slug']}/p{p}"
        look = (f"dig-a looked {where} --item KEY --seen \"what is printed there\" --because \"why it is right as it stands\" (one line, "
                f"its KEY above; asked again only if the line reads otherwise)")
        claim = (f"answer it, saying what holds it, which dig-a checks: dig-a looked {where} --item KEY --held-by PART/ROW[/COL] [--held-by …] "
                 f"(the units that, together, spell the line, in reading order) --seen \"what is printed there\" --because \"…\"; or, a line "
                 f"that is no print at all (show-through of the next leaf, a stain, an OCR invention): --not-print \"what it is\" instead of "
                 f"--held-by; the OCR's garbled reading of a line units hold ('Astios poy' for 'Autres pays'): --garbled-of PART/ROW instead. "
                 f"A cell of a table's printed head is PART/header/COLS (its columns joined by ','), placed by its box: a garbled head line is "
                 f"answered once its head cell is boxed where printed (dig-a pin TABLE/header/COLS --box …). Only when you looked at the "
                 f"print and none of these is true or you cannot tell: --untold \"what you tried and found\" instead (a person then sees the "
                 f"line with your finding)")

        def open_(us, kind):
            keep = []
            for u in us:
                a = answered.get((where, u["key"]))
                if a:
                    stays.append({"kind": "held", "where": where, "key": u["key"], "what": f"{kind}: {u['text'][:120]}",
                                  "by": a.get("by"), "because": a.get("because")})
                else:
                    keep.append(u)
            return keep
        lost, done = C.answered(slug, r)
        for u, a in done:
            stays.append({"kind": "held", "where": where, "key": u["key"], "by": a.get("by"),
                          "what": (f"said not print ({a['not_print']}): '{u['text'][:120]}'" if a.get("not_print") else
                                   f"left for a person ({a['untold']}): '{u['text'][:120]}'" if a.get("untold") else
                                   f"the OCR's garble of the line {', '.join(a['garbled_of'])} hold: '{u['text'][:120]}'" if a.get("garbled_of") else
                                   f"held by {', '.join(a.get('held_by') or [])}: '{u['text'][:120]}'"),
                          "because": (f"held by {', '.join(a['held_by'])}: " if a.get("held_by") else
                                      f"garbled by the OCR, held by {', '.join(a['garbled_of'])}: " if a.get("garbled_of") else
                                      f"could not tell ({a.get('untold')}): " if a.get("untold") else f"not print ({a.get('not_print')}): ")
                          + str(a.get("because") or "")})
        if lost:
            out.append({"kind": "held", "where": where,
                        "what": f"{len(lost)} printed lines no part holds where they are printed: "
                                + few((f"y≈{u['y']}‰ '{u['text'][:70]}' [{u['key']}]" + (f" (asked again: {u['asked_again']})"
                                            if u.get("asked_again") else "") for u in lost), 8, "; "),
                        "every": [f"y≈{u['y']}‰ '{u['text'][:120]}' [{u['key']}]" + (f" ({h})" if (h := C.standing_hint(slug, r, u, us_)) else "")
                                  for us_ in [C.holders(slug, p)["units"]] for u in lost],
                        "fix": f"dig-a coverage {where} shows each line and where its words are held. Extract or complete the part that holds "
                               f"the line, or put its box right (dig-a pin REF/ROW/COL --box …); print left out on purpose: dig-a left-out "
                               f"{r['slug']} {p} --why \"…\". A unit cut short (its text lacks the line's words) is completed with a "
                               f"correction and --seen, never answered. If the line IS held and the check is wrong about its place (a box a "
                               f"little off that you judge right, a warped scan the OCR misread), or it is no print, {claim}",
                        "cells": [u["text"][:80] for u in lost], "keys": {u["key"]: f"y≈{u['y']}‰ {u['text'][:120]}" for u in lost},
                        "answer_needs": "held-by or not-print"})
        twin = open_([u for u in r["unheld"] if u["how"] == "misplaced"], "misplaced")
        if twin:
            short = lambda x: (x or "").split("/", 2)[-1]
            record = twin_record(slug, p, twin)
            out.append({"kind": "held", "where": where,
                        "what": f"{len(twin)} printed lines two parts claim one printing of and this printing has none: "
                                + few((f"y≈{u['y']}‰ '{u['text'][:60]}' ({short(u.get('by'))} / {short(u.get('with'))}) [{u['key']}]"
                                            for u in twin), 6, "; ") + (f". {record}" if record else ""),
                        "every": [f"y≈{u['y']}‰ '{u['text'][:120]}' ({short(u.get('by'))} / {short(u.get('with'))}) [{u['key']}]" for u in twin],
                        "fix": f"one of the two parts is placed on the other's print: put its box where it is printed (dig-a view {where} "
                               f"--cells; dig-a pin REF/ROW/COL --box …)" + (", or, where a part read line by line and the page's blocks "
                               "reading both hold these lines, say which lines the block is (dig-a block TEXT/bNNN --part PART/rNNN-rNNN): "
                               "the part read line by line is the record of the print, and retiring it loses what is said above"
                               if record else "") + f"; or, if both places are right, answer: {look}",
                        "cells": [u["text"][:80] for u in twin], "keys": {u["key"]: f"y≈{u['y']}‰ {u['text'][:120]}" for u in twin}})
        if r.get("unsure"):
            key = Lk.key_of("held-unsure", where, [f"p{p}"])
            a = answered.get((where, key))
            if a:
                stays.append({"kind": "held", "where": where, "key": key, "what": "not checked: the OCR is unsure of the page",
                              "by": a.get("by"), "because": a.get("because")})
            else:
                n = sum(r["set_aside"].values())
                out.append({"kind": "held", "where": where, "key": key,
                            "what": f"not checked: the OCR is unsure of this page ({n} of {n + r['words']} words set aside: "
                                    f"{', '.join(f'{v} {k}' for k, v in r['set_aside'].items() if v)}), so no line can be said held or not",
                            "fix": f"look at the page against its parts yourself (dig-a view {where}); OCR it again if the scan allows "
                                   f"(dig-a ocr {r['slug']} {p}); then answer: dig-a looked {where} --item {key} --seen \"…\" --because \"…\""})
    return out


def twin_record(slug: str, page: int, twin: list[dict]) -> str:
    from . import blocks as _B, witness as _W
    from .element import Element as _E
    kinds: dict = {}

    def kind(ref):
        if ref not in kinds:
            kinds[ref] = None
            try:
                el = _E(lib.Ref.parse(ref))
                st = el.state()
                if st["kind"] == "text" and st.get("base"):
                    kinds[ref] = ("blocks" if _B.is_blocks_reading(el.reading(st["base"])) else "lines", el)
            except Exception:          # noqa: BLE001
                pass
        return kinds[ref]
    said = []
    for u in twin:
        refs = ["/".join(str(x or "").split("/")[:3]) for x in (u.get("by"), u.get("with"))]
        ks = [kind(r) for r in refs if r]
        if len(ks) == 2 and all(ks) and {k[0] for k in ks} == {"blocks", "lines"}:
            lines_el = next(k[1] for k in ks if k[0] == "lines")
            blocks_el = next(k[1] for k in ks if k[0] == "blocks")
            s = (f"{lines_el.ref.element} holds these lines as printed, {blocks_el.ref.element} as the blocks reading's paragraphs; "
                 f"without {lines_el.ref.element} the page would lose {_W.lose_said(lines_el)}")
            if s not in said:
                said.append(s)
    return " ".join(said[:3])


def picture_items(slug: str, pages) -> list[str]:
    from . import items as I, pictures as PX
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=set(pages)):
        st = el.state()
        if not st["rows"] or st.get("retired") or I.working(el, st):
            continue
        idx = PX.index(el, st)
        out += [f"{el.ref}: {m}" for m in PX.missing(el, st)]
        out += [f"{el.ref}: picture {k[1]} lost its place in the text" for k in idx if k[0] == "lost"]
        if any(r for k, rs in idx.items() if k[0] != "lost" for r in rs or []):
            try:
                out += [f"{el.ref}: {m}" for m in PX.box_problems(el, st)]
            except Exception:          # noqa: BLE001
                pass
    return out


def header_part_items(slug: str, pages) -> list[tuple[str, list[dict]]]:
    from . import items as I, pin as P
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=set(pages)):
        st = el.state()
        if st["kind"] != "table" or not st["rows"] or st.get("retired") or I.working(el):
            continue
        try:
            hs = P.placement(el).get("header_small") or []
        except Exception:          # noqa: BLE001
            hs = []
        if hs:
            out.append((str(el.ref), hs))
    return out


def placement_items(slug: str, pages, unit: dict | None = None) -> list[str]:
    from . import harness as H, items as I, pin as P
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=set(pages)):
        if not el.state()["rows"] or el.state().get("retired") or I.working(el):
            continue
        if unit is not None and H.box_rules_on(slug, unit, False, el.ref.page):
            out += H.placement_problems(el, True)
            continue
        pl = P.placement(el)
        if pl["missing"]:
            out.append(f"{el.ref}: {len(pl['missing'])} cells with neither a box nor a reason")
        if pl["off_page"]:
            out.append(f"{el.ref}: boxes off the page ({', '.join(pl['off_page'][:3])})")
        out += [f"{el.ref}: {m}" for m in pl["suspect"][:20]]
        if not pl["missing"] and not pl["reviewed"]:
            out.append(f"{el.ref}: nobody looked at its boxes since they last changed")
    return out

def _held_cached(el, st: dict, dec: bool, tol) -> set:
    return set(held_sums(el, st, dec, tol))


def held_sums(el, st: dict, dec: bool, tol) -> dict:
    return {k: v for k, v in cell_sums(el, st, dec, tol).items() if v.get("holds")}


_HOLDING_MEMO: dict = {}


def _read_holding(path: Path) -> dict:
    try:
        st = path.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    k = str(path)
    hit = _HOLDING_MEMO.get(k)
    if hit is not None and hit[0] == sig:
        return hit[1]
    try:
        memo = lib.read_json_shared(path) or {}
    except Exception:          # noqa: BLE001
        memo = {}
    if len(_HOLDING_MEMO) > 16:
        _HOLDING_MEMO.clear()
    _HOLDING_MEMO[k] = (sig, memo)
    return memo


def cell_sums(el, st: dict, dec: bool, tol) -> dict:
    from . import pin
    path = lib.cache_dir(el.ref.slug) / "holding.json"
    key = f"{el.ref}|{pin.fingerprint(st)}|{dec}|{tol}"
    memo = _read_holding(path)
    if key in memo and isinstance(memo[key], dict) and all("holds" in v for v in memo[key].values()):
        import copy
        return {tuple(k.split("|", 1)): copy.deepcopy(v) for k, v in memo[key].items()}
    try:
        held = holding_sums(st, dec, tol, every=True)
    except Exception:          # noqa: BLE001
        held = {}
    memo = {k: v for k, v in memo.items() if not k.startswith(f"{el.ref}|")}
    memo[key] = {f"{r}|{c}": v for (r, c), v in held.items()}
    try:
        lib.write_json(path, memo)
        st_f = path.stat()
        _HOLDING_MEMO[str(path)] = ((st_f.st_mtime_ns, st_f.st_size), memo)
    except Exception:          # noqa: BLE001
        pass
    return held


def ocr_filter(el, st: dict, off: list[dict], whys: dict | None = None, habits: dict | None = None,
               said: dict | None = None) -> tuple[list[dict], dict]:
    from . import words
    from .viewer import _word_at
    if not off:
        return off, {}
    habits = ocr_habits(el.ref.slug) if habits is None else habits
    got = words.load_words(el.ref.slug, el.ref.page) or {"engines": {}}
    opened = {(i.get("row"), i.get("col")) for i in st["issues"].values() if i["open"]}
    src = lib.source(el.ref.slug)
    dec, tol = numfmt.of(el.ref.slug, el.ref), src.get("sum_tolerance")
    held = _held_cached(el, st, dec, tol)
    from . import pin
    order = list(st["rows"])
    keep, skipped = [], {}
    for c in off:
        ew = {e: (_word_at(r.get("tokens") or [], c["box"]) or {}).get("text") for e, r in got["engines"].items()} if c.get("box") else {}
        i = order.index(c["row"]) if c["row"] in order else -1
        nb = tuple(pin.dg(pin.main_fig((st["rows"][order[j]] or {}).get(c["col"]) or "")) for j in (i - 1, i + 1) if 0 <= j < len(order) and i >= 0)
        ok, why = ocr_worth(c, (st["rows"].get(c["row"]) or {}).get(c["col"]), ew, (c["row"], c["col"]) in opened, habits,
                            (c["row"], c["col"]) in held, nb, dec)
        if said is not None:
            said[(c["row"], c["col"])] = why
        if ok:
            keep.append(c)
        else:
            if whys is not None:
                whys[(c["row"], c["col"])] = why
            skipped[why.split(" (")[0]] = skipped.get(why.split(" (")[0], 0) + 1
    return keep, skipped


# print-fact: the OCR may read only the footnote key printed raised before a figure
RAISED_KEY = "the OCR read only the raised key"


def ocr_cells(el, st: dict, habits: dict | None = None) -> list[tuple[dict, str]]:
    from . import pin, viewer
    side = pin.load(el, st)
    if side is None or side["stale"]:
        return []
    att, _ = viewer.element_attention(el)
    wait = {(e["row"], e["col"]) for e in att if e["kind"] == "figure" and not e.get("done") and e.get("for_agent")}
    cells = [c for c in side["cells"] if (c["row"], c["col"]) in wait]
    if not cells:
        return []
    said: dict = {}
    try:
        ocr_filter(el, st, cells, habits=habits, said=said)
    except Exception:          # noqa: BLE001
        said = {}
    keys = el.keys(st) if st.get("base") else {}
    out = []
    for c in cells:
        v = (st["rows"].get(c["row"]) or {}).get(c["col"])
        tok = pin.dg(c.get("token") or "")
        key = pin.lead_key(v) or pin.dg(keys.get((c["row"], c["col"])) or "")
        why = RAISED_KEY if tok and key and tok == key else said.get((c["row"], c["col"])) or "the OCR reads another figure"
        out.append((c, why))
    return out


def ocr_item(el, st: dict, habits: dict | None = None) -> dict | None:
    from . import firstlook
    got = ocr_cells(el, st, habits)
    figs = {(c["row"], c["col"]) for c, _ in got}
    rest = [p for p in firstlook.places(el, st) if not (p["kind"] == "figure" and (p["row"], p["col"]) in figs)]
    if not got and not rest:
        return None
    ref = str(el.ref)
    show = [f"{c['row']}/{c['col']} {(st['rows'].get(c['row']) or {}).get(c['col'])!r}" + (f" OCR {c['token']!r}" if c.get("token") else "")
            + f" ({why})" for c, why in got] + [firstlook.say_place(p) for p in rest]
    return {"what": f"{len(show)} places an agent looks at first (the OCR or another reading reads otherwise, a sum nothing explains), "
                    "not looked at yet: " + few(show, 8, "; "),
            "every": show,
            "fix": f"dig-a first-look {ref} (the sums, then both reader families on a close crop of each place: what they settle is "
                   "recorded, nobody is asked; a sum gap nothing explains waits for you with the readers' reads: find what happened (misreads, a line, a print error: first-look --in-print iNNN --seen); the rest stays a doubt with what was "
                   f"tried). Then your eye on what is left (dig-a view {ref}/ROW/COL): as printed, dig-a confirm {ref}/ROW/COL --issue iNNN "
                   f"--seen \"what is printed\"; otherwise dig-a fix {ref}/ROW/COL --to … --expect … --seen \"…\" --reason \"…\"; cannot "
                   "tell: dig-a decide, and a person sees it with what was tried. The hint in brackets is what dig-a makes of the OCR's "
                   "reading, not evidence",
            "cells": [f"{c['row']}/{c['col']}" for c, _ in got] + [p["issue"] or f"{p['row']}/{p['col']}" for p in rest]}


def ocr_lines(slug: str, unit: dict) -> list[str]:
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=set(unit.get("pages") or [])):
        try:
            st = el.state()
            if not (_live(el, st) and st["kind"] in ("table", "text") and st["rows"]):
                continue
            it = ocr_item(el, st)
        except Exception:          # noqa: BLE001
            continue
        if it:
            out.append(f"  [ocr] {el.ref}: {it['what']}" + (":" if every_line(it) else ""))
            out += [f"      {x}" for x in every_line(it)]
    return out


def _counts(items: list[dict]) -> dict:
    n = {}
    for it in items:
        n[it["kind"]] = n.get(it["kind"], 0) + 1
    return n


def book(slug: str, only: str | None = None) -> list[dict]:
    from . import harness as H
    _, st, _ = H.state(slug)
    times, L, steps = unit_times(slug), lessons(), project_steps()
    cu = catch_up_steps(slug)
    todo = [(uid, u) for uid, u in st.items() if u["unit"].get("kind") != "plan" and not (only and uid != only)
            and (u["state"] == "done" or (only and uid == only))]
    pre = unit_items_all(slug, [u["unit"] for _, u in todo])
    ow = {} if only else H.owed(slug)
    out = []
    for uid, u in todo:
        c = checklist(slug, u["unit"], times, L, steps, pre=pre.get(uid), handin=bool(only), owed=ow.get(uid))
        c["behind"] = behind(c, cu)
        out.append(c)
    out.sort(key=lambda c: (c["step_since"], c["since"] or "", -len(c["items"])))
    return out


def up_to_date(c: dict) -> bool:
    return not c["items"]


def summary(cls: list[dict]) -> dict:
    n = {"units": len(cls), "up_to_date": sum(1 for c in cls if up_to_date(c)), "stale": sum(1 for c in cls if not up_to_date(c)),
         "items": sum(len(c["items"]) for c in cls), "refreshed": sum(1 for c in cls if c["refreshes"]), "by_kind": {},
         "mechanical": sum(1 for c in cls for it in c["items"] if it.get("mechanical")),
         "with_lessons": sum(1 for c in cls if any(it.get("lessons") for it in c["items"]))}
    for c in cls:
        for k, v in c["counts"].items():
            n["by_kind"][k] = n["by_kind"].get(k, 0) + v
    return n


def brief(slug: str, c: dict) -> str:
    from . import harness as H
    uid = c["unit"]
    pages = c["pages"]
    lines = [f"You refresh one accepted unit of the book `{slug}` (dig-a, repository {lib.home().parent}): unit {uid}, "
             f"pdf pages {pages[0]}-{pages[-1]}." if pages else f"You refresh unit {uid} of `{slug}`.",
             f"It was accepted {str(c['accepted'])[:16]} (dig-a project step {c['step_accepted']}); dig-a is now at step {c['step_now']}. "
             "A refresh is a unit run that starts from the work already done (R74): what is right stays, and anything on these pages that is "
             "not up to what dig-a asks today is yours to put right, by the list below and by what you see on the page.",
             "",
             "Rules (AGENTS.md applies; these matter most here):",
             "- Keep what is right; read again what is not. A table or text whose reading is wrong, incomplete or lacks what today's dig-a "
             "records (a text read line by line with no blocks; a contents page read as a plain table; a figure never read as a figure; a table "
             "whose columns or rows are wrong) is read again: `dig-a reread REF` (texts: `--blocks`; contents and indexes: `--contents`), "
             "compare it with what is there (`dig-a diff`, the page image), and adopt it with the reason (`dig-a adopt REF READING --reason …`) "
             "only when it is better; corrections made before are carried or shown by adopt. Rows that are not printed as rows are dropped "
             "(`dig-a drop … --seen`), an element that should not exist is retired with why. Say in the report what you read again and why.",
             "- A value you change is a correction like any other: `dig-a fix … --expect OLD --seen \"what is printed\"`. Arithmetic and OCR say where "
             "to look, not what to write. A misprint stays, with a note and --why.",
             "- Mechanical items (pins) first: they need no judgement and may clear other items (OCR cells).",
             "- Answer nothing new: reply only to a comment that is open on these pages (it is in the list).",
             "- A lesson marked 'check whether this applies' is the maintainer's words about another page: look for the same thing here, fix it "
             "if it is there, and say in the report what you found.",
             "- An item whose fix names `dig-a looked` states a fact and asks: look, and if the page is right as it stands answer it with that "
             "command (what you saw, why it stays). Never change the page to make an item go away.",
             "- The record of the print is the parts: a part read line by line holds the printed lines, their words as printed (a word "
             "broken at a line's end, leaders, dashes) and their boxes. A blocks reading of the page (`--blocks`) is the vision model's "
             "reading of the build: lines joined into paragraphs, its own punctuation and boxes. Where both hold the same print, the build "
             "names the part's lines (`dig-a block TEXT/bNNN --part cL/r001-r004`); it does not replace them. Before retiring a part, "
             "`dig-a retire REF --dry-run` says what would go with it.",
             "- What you make is new work and is held to today's hand-in (`harness done --refresh` refuses it otherwise): an element made "
             "in this refresh (the page's text from a blocks reading, a table it made) gets a name, is part of an item, and its boxes are "
             "looked at (`dig-a pin REF --reviewed`). The list grows as you make things: `dig-a harness refresh-list` again after adopting.",
             "- Leave a doubt open rather than guess; give it a reason code.",
             "- An explanation that rests on a footnote, a heading or another table cites it (--cites fn:1, head:\"Tot. (1)\", pN/TABLE/ROW/COL). A doubt "
             "settled wrongly before (a 'misprint kept' that a footnote explains) is settled again, keeping its history: dig-a confirm REF --issue iNNN "
             "--resettle --outcome \"not an error\" --why false-alarm --evidence footnote --cites fn:N --seen \"…\" --note \"why\".",
             "- To read a figure: dig-a view REF/ROW/COL (500 dpi, with room around it); dig-a view REF/ROW for the whole line.",
             "",
             f"The list ({len(c['items'])} items; `dig-a harness refresh-list {slug} {uid}` prints it again as you go):"]
    for s_ in c.get("stays") or []:
        lines.insert(len(lines) - 1, f"Answered before, not asked again while the fact is the same ({s_['by']}): [{s_['kind']}] {s_['where']}: "
                     f"{s_['what'][:160]} — stays because: {s_['because']}")
    for i, it in enumerate(c["items"], 1):
        lines.append(f"{i}. [{it['kind']}] {it['where']}: {it['what']}")
        ev = every_line(it)
        if ev:
            lines.append(f"   every one ({len(ev)}): " + "; ".join(ev))
        lines.append(f"   why: {it['why']}")
        lines.append(f"   fix: {it['fix']}")
        for L in (it.get("lessons") or [])[:3]:
            lines.append(f"   lesson {L['id']} (after this unit was accepted): \"{L['words'][:200]}\"")
    if not c["items"]:
        lines.append("(nothing: the unit is up to date; finish at once)")
    lines += ["",
              "Report (a file): per item what you did or why it stays (by item number), values changed (cell, before, after, seen), what you did "
              "not verify, minutes spent, and a last line `harness:` saying what in this refresh brief or dig-a got in your way (or `harness: nothing`). "
              f"File that line yourself if it is not nothing: dig-a complaints {slug} --file {uid} --text \"…\".",
              f"Finish with: dig-a harness done {slug} {uid} --refresh --report <file> --by <you>. It reruns the unit's checks, refuses a replaced "
              "table or a correction without --seen (a relation or a move dig-a checked stands for it), and records the unit as up to date with today's system and what is left.",
              "Do not edit events.jsonl or readings by hand, do not change dig-a's code, do not commit."]
    return "\n".join(lines)


def changes_since(slug: str, unit: dict, at: str) -> dict:
    from .element import all_elements
    out = {"corrections": [], "unseen": [], "adopted": [], "dropped": [], "retired": [], "events": 0}
    for el in all_elements(slug, retired=True, pages=set(unit.get("pages") or [])):
        for e in el.events():
            if str(e.get("at") or "") < at:
                continue
            out["events"] += 1
            if e["event"] == "correct":
                rec = f"{el.ref}/{e.get('row')}/{e.get('col')} {e.get('before')!r} -> {e.get('after')!r}"
                out["corrections"].append(rec)
                if not e.get("seen") and not by_arithmetic(e) and not by_move(e):
                    out["unseen"].append(rec)
            elif e["event"] == "adopt" and any(x["event"] == "adopt" and str(x.get("at") or "") < at for x in el.events()):
                out["adopted"].append(str(el.ref))
            elif e["event"] == "drop":
                out["dropped"].append(f"{el.ref}/{e.get('row')}")
            elif e["event"] == "retire":
                out["retired"].append(str(el.ref))
    return out


def by_arithmetic(e: dict) -> bool:
    ev = (e.get("fact") or {}).get("evidence") or []
    return any(isinstance(x, dict) and x.get("kind") == "relation" and x.get("holds") for x in ev)


def by_move(e: dict) -> bool:
    return ((e.get("evidence") or {}).get("basis") == "move") and bool(e.get("evidence", {}).get("issue"))


def refresh_problems(ch: dict) -> list[str]:
    p = []
    if ch["unseen"]:
        p.append("corrections without --seen (what is printed), a relation dig-a checked or a move it checked: " + "; ".join(ch["unseen"][:5]))
    return p


def costs(slug: str) -> dict:
    import statistics
    from . import harness as H
    first_min, ref_min, claim, done_claim = [], [], {}, {}
    for e in H.events(slug):
        t = _ts(e.get("at"))
        if e["event"] == "claimed":
            done_claim[e.get("unit")] = t
        elif e["event"] == "done" and done_claim.get(e.get("unit")) and t:
            first_min.append((t - done_claim.pop(e["unit"])) / 60)
        elif e["event"] == "refresh_claimed":
            claim[e.get("unit")] = t
        elif e["event"] == "refreshed" and claim.get(e.get("unit")) and t:
            ref_min.append((t - claim.pop(e["unit"])) / 60)
    first_usd, ref_usd = [], []
    for r in lib.read_jsonl(lib.source_dir(slug) / "costs.jsonl"):
        if r.get("kind") == "refresh" and r.get("status") == "refreshed":
            ref_usd.append(r.get("total_usd") or 0)
        elif r.get("status") == "done" and r.get("unit") != "plan":
            first_usd.append(r.get("total_usd") or 0)
    med = lambda xs: round(statistics.median(xs), 2) if xs else None
    return {"refreshes": len(ref_min), "min_refresh": med(ref_min), "min_first": med(first_min), "usd_refresh": med(ref_usd),
            "usd_first": med(first_usd), "refresh_cost_rows": len(ref_usd)}
