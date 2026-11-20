"""R51: bring accepted units up to the current system.

A unit accepted weeks ago was read under the rules and tools of its day. Since then dig-a learned things (printed structure, pins,
names, reason codes, OCR noise, sum explanations) and the maintainer's comments taught lessons. Nothing revisited the old units, so
the same remark came back on page after page. This module lists, per accepted unit, what today's system expects and the unit lacks
(`checklist`), so an agent fixes only that list and keeps the work done (`brief`), and the unit records the system it is up to date
with (`refreshed` events in harness-log.jsonl, written by `harness done --refresh`).

Deterministic: nothing here reads a page or calls a model. The checklist's kinds:

  structure   a table with no printed header recorded (R1)
  roles       a line holding only a label (a year, a heading) with no row role: the print sets it across the table (c006)
  pins        a table or text not pinned, pinned by older code (pin.PIN_CODE) or changed since it was pinned (R2, R11)
  names       an element with no name (R46)
  items       an element with content that is part of no item: the page's structure (R61), not mechanical (the agent decides the items)
  reasons     an open doubt, held digit or misprint with no reason code (R45)
  ocr         cells the page's OCR reads otherwise, never checked against the print (R41; OCR noise is not one, R49)
  sums        a sum doubt open with no attempt to explain it, or with dig-a's explanation not yet looked at (R50, c007, c008)
  cites       a settlement, decision or note whose words name a footnote, heading or another table and cite nothing (R52)
  held        printed lines no part holds where they are printed (coverage.py), each answerable on its own; lines a part that
              stands on another part's print claims (misplaced); a page whose words the OCR is unsure of (not checked) (R77)
  comments    a reviewer's comment open on the unit's pages (R19)
  lesson      a lesson from a comment made after the unit was accepted that dig-a cannot decide for this unit: "check whether
              this applies", with the comment's words

Lessons: every comment (all books) and every diga-scoped complaint fixed or filed after the unit's acceptance (or last refresh).
A comment reaches the unit by its recorded reach (project: every book; book or none recorded: its own book; table or cell: only the
unit holding its page). Its words (and its cause's) are matched to the kinds above; it applies when the unit has an item of one of
those kinds (the same gap, decided by dig-a), and is then named on that item. A comment matching no kind becomes a `lesson` item for
the agent to decide; a comment answered as "no error" that matches no kind (a question) is not a lesson. A diga-scoped complaint
only annotates items (the tool was fixed since: redoing the item takes the fix); it never makes an item by itself.
"""
from __future__ import annotations

import re

from . import lib, numfmt

CHECKLIST = 23         # 23: typed, figures an agent typed where the vision model read another and nothing says what is printed (R111). 22: slips, runs of figures printed a line or more off the lines the table has them on, not raised by check:slip yet (R115). 21: facts, open doubts whose decision is a paragraph with no fields (R114). 20: waits, open doubts whose place elsewhere in the book is read since they were left waiting on it (R110). 19: figures, cells of a column of figures that are not figures as the book prints them (R109). 18: build lists lines of a part the build names line by line and leaves out (R104: blocks.unplaced_lines). 17: structure lists a line of column heads printed in the body and left as data (a block's periods, items.period_head_rows): the header's lowest level when it is the first line, else role head. 16: refs also lists cells that hold their footnote key twice, set aside and again at the end of their text (printrefs.key_in_text), and a key printed in combined form ('3) *', '12) 13)') is read as all its marks (marks.tokens). 15: left, open doubts the agent's own decision settles (a misprint or rounding read as printed; a value to use said to close a sum with no claim), listed not refused; sums also lists sum-off doubts an agent or a script raised. 14: ocr lists every figure the viewer leaves to a person because the OCR reads another (refresh.ocr_cells), sparing only those with evidence for the settled value (OCR_EVIDENCE), each with dig-a's reason as a hint. 13: build lists blocks read before running text kept the print's dashes (R81: a hyphen where the old cell rules may have put one for a dash). 12: placement lists head cells boxed on part of their print (answerable); build lists a line of a block on a part's print. 11: build lists blocks that stand on the same print (a line of a block on a part's print too) and lines the print sets apart inside a paragraph; placement lists header cells boxed in part; structure says where a row that repeats the head is printed and checks an answer against it (R78). 10: held, printed lines no part holds where they are printed (coverage by place, R77). 8: refs, printed references with no target (R69). 7: roles also lists lines of words only (R68). 6: placement also lists cells off their table's grid (R66). 3: pins lists figures with no box of their own (c009). 4: coverage (R55). 5: items (R61), pictures (R62), placement (R24). Raise when a kind is added or a kind's rule changes: units refreshed under an older checklist are listed again
SKIP_EL = ("head", "footnotes", "marks", "text", "contents")
SCRATCH = re.compile(r"raw|scratch|trial|tmp", re.I)
KINDS = ("structure", "build", "roles", "pins", "names", "items", "reasons", "ocr", "sums", "figures", "slips", "typed", "left", "cites", "coverage", "pictures", "placement", "refs", "held", "waits", "facts", "comments", "lesson")
KIND_WHY = {
    "structure": "the extraction must be faithful to the print: without the printed header the columns cannot be read as printed (R1)",
    "build": "a page is shown as a reader takes it in: its parts in reading order, nested as the page nests them (R72, R74)",
    "roles": "a line printed across the table (a year, a heading) stored as a first-column value reads as data with empty cells (c006)",
    "pins": "every printed figure is traced to its place on the page; boxes made by older code may be off where pin has improved (R2, R11)",
    "names": "a reviewer reads names, not ids (R46)",
    "items": "a page opens on the things a reader names (an entry, an article, a table) and shows their parts when one is picked (R61)",
    "reasons": "why a digit is held, a doubt open or a misprint kept is a code from the closed list, so it can be counted and shown (R45)",
    "ocr": "a cell the OCR reads otherwise and nobody checked is shown to the reviewer as a problem (R41)",
    "sums": "a sum doubt reaches the reviewer only after dig-a and the agent tried to explain it (R50, comments c007, c008)",
    "figures": "a cell of a column of figures that is not a figure ('78!') states no number: every sum counts it as nothing, and the reader put a stray character for a digit it did not make out (anuario-es-1943 pdf 65)",
    "slips": "a run of figures the reader put a line or more off their labels gives every figure of it to the wrong line; dig-a finds it on the page and says what shows it, and it is fixed by moving the reader's figures back or reading in bands, never by typing the table (R115)",
    "typed": "a figure an agent typed where the vision model read another is a correction of the model's reading with no word of what is printed: the readers read it on a crop first, and the agent's eye only where they still disagree, saying what it saw (R111; tabgencom p62 Embarcations typed 1.734, read 1.731)",
    "left": "a doubt the agent's own decision settles is not a question for a person: a slip read as printed is settled so, and a value a sum proves is restored with the claim dig-a checks (R82, R89)",
    "cites": "an explanation that rests on a footnote, a heading or another table cites it, so the reviewer sees and is pointed at it (R52)",
    "coverage": "a footnote that defines the area a figure covers is recorded as a coverage note, so a question about the record can use it (R55)",
    "pictures": "a picture printed in the text is kept as a picture with its own id and a box that fits its ink, never as a look-alike character (R62)",
    "placement": "every cell is boxed or says why not, no box is far too small or too large for its text, and someone looked (R24)",
    "refs": "a footnote mark, 'see Table 12' or '(continued)' leads the reader to what it points at, wherever in the book it is printed (R69)",
    "held": "every printed line is held by the part that stands where it is printed; the same words printed elsewhere hold nothing (R77)",
    "waits": "print elsewhere in the book that settles a doubt is read and the doubt settled with it; a doubt left waiting on a place not read yet names it, and comes back when it is read (R110)",
    "facts": "what an agent records about a figure is data with fields the viewer draws (an equation over cells, digits held, what a crop showed), not a paragraph nobody reads (R114)",
    "comments": "the maintainer's comment is open on these pages (R19)",
    "lesson": "a comment after this unit was accepted taught something dig-a cannot decide here",
}
# words of a lesson -> the kinds it is about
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

# An item names at most a few of its cells in its line; the rest are counted, never dropped (c137, c228, c230, c231, c233): the line
# says '… and K more' and the command that prints every one (`harness refresh-list SLUG UNIT --all`); the brief prints them all.
CUT = re.compile(r"… and (\d+) more\b")


def few(xs, n: int = 8, sep: str = ", ") -> str:
    """The first n of a list said in an item's line, then '… and K more' when there are more (the item keeps every one)."""
    xs = [str(x) for x in xs]
    return sep.join(xs[:n]) + (f" … and {len(xs) - n} more" if len(xs) > n else "")


def every_line(it: dict) -> list[str]:
    """Every entry of an item whose line names only some (few): [] when the line names them all."""
    cut = CUT.search(f"{it.get('where', '')} {it.get('what', '')}")
    return list(it.get("every") or []) if cut or it.get("show_every") or it.get("clipped") else []


# ---- how accepted units catch up with a change (part C of R52: "are all improvements taken in unit update reruns?") ------------------
# A project step (and a book step that changes the brief or checks) says which refresh item covers what it changed (`--refresh-item KIND`),
# or why none is needed (`--no-refresh-because`). A project step naming an item also raises CHECKLIST, so every unit refreshed under an
# older checklist is listed again. The step records both; `harness refresh-list` shows per unit the steps it has not caught up with.
ITEM_SINCE = {k: 1 for k in ("structure", "roles", "pins", "names", "reasons", "ocr", "sums", "comments", "lesson")} | {"cites": 2, "ocr": 14, "left": 15, "sums": 15, "pins": 3, "coverage": 4, "items": 5, "pictures": 5, "placement": 12, "refs": 16, "roles": 7, "build": 18, "held": 10, "structure": 17, "figures": 19, "waits": 20, "facts": 21, "slips": 22, "typed": 23}


# R81: from this reading prompt on, running text keeps the print's own characters; before it, the rules for a table's cells ("a printed
# dash standing for a value is '-'", thousands without the gap) were given for text too, and the model wrote ':-' for a printed ':—'.
TEXT_AS_PRINTED = "2026-11-17a"
_MATH = re.compile(r"\$\$.*?\$\$|\$[^$]*\$", re.S)
_DASH_AS_HYPHEN = re.compile(r"[:;,.]\s?-(?![-\w])|(?<=\w)\s-\s(?=\w)")


def whole_page(box) -> bool:
    """A reading of the whole page: no box, or one that covers it (censo-ejidal c033: a page first read in a lower region keeps that
    box on every reread; `--box 0 0 1000 1000` reads it whole, and must count as read whole)."""
    return not box or (box[0] <= 5 and box[1] <= 5 and box[2] >= 995 and box[3] >= 995)


def hyphens_for_dashes(rows: list[dict], cells: dict) -> list[tuple[str, str]]:
    """[(row, the words around it)] for each place in a blocks reading's running text (no table block, no block that is a part) where a
    lone hyphen stands as a dash would: after a colon or stop at a word's end (':-', '.-'), or between spaces inside a sentence. A fact
    about the text only: whether the print has a dash there is for someone looking at the page."""
    out = []
    for r in rows:
        if r.get("role") in ("table", "display") or r.get("part"):
            continue
        t = _MATH.sub(" ", str((cells.get(r["id"]) or {}).get("text") or ""))      # a minus in a formula is no dash
        for m in _DASH_AS_HYPHEN.finditer(t):
            out.append((r["id"], t[max(0, m.start() - 20):m.end() + 12].replace("\n", " ")))
    return out


def catch_up(items: str | None, because: str | None, project: bool = True, last_checklist: int | None = None) -> dict:
    """The gate: {"refresh_items": [...], "checklist": CHECKLIST, "no_refresh_because": …} to record with the step, or FolioError.
    `last_checklist`: the checklist recorded with the previous project step; a project step naming an item must have raised it since."""
    ks = [k.strip() for k in (items or "").split(",") if k.strip()]
    if not ks and not (because or "").strip():
        raise lib.FolioError("say how accepted units catch up with this step: --refresh-item KIND (the item of src/diga/refresh.py that covers "
                             f"the change; kinds: {', '.join(KINDS)}), or --no-refresh-because \"…\" (e.g. a viewer-only change, nothing a unit holds)")
    bad = [k for k in ks if k not in KINDS]
    if bad:
        raise lib.FolioError(f"--refresh-item {', '.join(bad)}: not a refresh item; the kinds are {', '.join(KINDS)} (add one to refresh.py first)")
    if ks and project and last_checklist is not None and CHECKLIST <= last_checklist:
        raise lib.FolioError(f"--refresh-item {', '.join(ks)}: raise refresh.CHECKLIST (now {CHECKLIST}, as at the last project step) and set "
                             "ITEM_SINCE for the item, so every unit refreshed under the older checklist is checked for it again")
    return {"refresh_items": ks, "checklist": CHECKLIST, "no_refresh_because": (because or None) if not ks else None}


def catch_up_steps(slug: str) -> list[dict]:
    """The system changes units must catch up with: project steps and this book's steps, each {at, what, items, source}, oldest first."""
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
    """The steps a unit has not caught up with: made after it was accepted or last refreshed, or whose item's checklist is newer than the
    one it was refreshed under; each with the item kinds it still has open of those named ([] when the unit holds no such gap)."""
    since = c.get("since") or ""
    ck = (c.get("refreshed_system") or {}).get("checklist", 0) if c.get("refreshed_system") else 0
    open_kinds = set(c["counts"])
    out = []
    if c.get("refreshed_system") and ck < CHECKLIST:        # refreshed under an older checklist: the items added or changed since
        newer = sorted(k for k, v in ITEM_SINCE.items() if v > ck)
        out.append({"at": "", "what": f"checklist {ck} -> {CHECKLIST}", "items": newer, "source": "checklist", "open": [k for k in newer if k in open_kinds]})
    for st in steps:
        if st["at"] > since or any(ITEM_SINCE.get(k, 0) > ck for k in st["items"]):
            out.append({**st, "open": [k for k in st["items"] if k in open_kinds]})
    return out


# ---- the system's version --------------------------------------------------------------------------------------------------------

def project_steps() -> list[str]:
    """The times of dig-a's project steps (a step recorded twice within 10 minutes counts once)."""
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
    """The project step dig-a was at, at time `at`: the number of steps recorded before it."""
    steps = project_steps() if steps is None else steps
    return sum(1 for s in steps if at and s <= at)


def system() -> dict:
    """Today's system: {step, checklist, pin_code, label}."""
    from . import pin
    n = len(project_steps())
    return {"step": n, "checklist": CHECKLIST, "pin_code": pin.PIN_CODE, "label": f"step {n} · checklist {CHECKLIST} · pin {pin.PIN_CODE}"}


def _ts(s):
    import datetime as dt
    try:
        return dt.datetime.fromisoformat(str(s)).timestamp()
    except (TypeError, ValueError):
        return None


# ---- lessons -------------------------------------------------------------------------------------------------------------------

def lesson_kinds(text: str) -> list[str]:
    text = re.sub(r"^\s*\[[^\]]*\]\s*", "", text or "")       # the viewer's target prefix ('[column header: …]') is not the comment's words
    k = [kind for kind, rx in LESSON_RX if re.search(rx, text, re.I)]
    if "structure" in k and re.search(r"\bbox", text, re.I) and not re.search(r"faithful|role|span|year|layout pieces", text, re.I):
        k.remove("structure")          # "the box doesn't include the headers": a remark on the box, not on the recorded structure
    if not k and LEGACY.search(text):
        k = ["structure", "pins"]      # "is this run before the changes?": the legacy gaps
    return k


def lessons() -> list[dict]:
    """Every lesson of every book: comments (with their cause and reach) and diga-scoped complaints (fixed or filed).
    {id, slug, source, comment|complaint, at, page, ref, reach, words, kinds, no_error, open}."""
    from . import harness as H, viewer
    out = []
    for slug in H.books():
        try:
            cms = viewer.comments(slug)
        except Exception:          # noqa: BLE001  (a book whose comments cannot be read teaches nothing here)
            cms = []
        cs = H.complaints(slug)
        for c in cms:
            cause = H.comment_cause(slug, c["id"]) or {}
            reach = H.comment_reach(slug, c["id"], cause)["reach"]
            ctext = " ".join(f"{cs[x]['text']} {cs[x].get('how') or ''}" for x in cause.get("complaint") or [] if x in cs)
            words = " ".join(str(c.get("text") or "").split())
            no_error = cause.get("no_error")
            kinds = lesson_kinds(words) or lesson_kinds(f"{ctext} {no_error or ''}")      # the comment's own words first, else its cause's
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
            if c["scope"] != "folio" or c["status"] == "rejected" or c["id"] in from_comments:
                continue
            out.append({"id": f"{slug}/{c['id']}", "slug": slug, "source": "complaint", "complaint": c["id"], "at": fixed_at.get(c["id"]),
                        "page": None, "ref": None, "reach": "project", "words": " ".join(str(c["text"]).split()),
                        "kinds": lesson_kinds(f"{c['text']} {c.get('how') or ''}"), "no_error": False, "open": c["status"] == "open",
                        "status": c["status"]})
    return out


def reaches(lesson: dict, slug: str, pages: set, since: str | None) -> bool:
    """Whether a lesson reaches a unit (book `slug`, `pages`) accepted or last refreshed at `since`."""
    if not lesson.get("at") or (since and lesson["at"] <= since):
        return False
    r = lesson.get("reach")
    if r == "project":
        return True
    if lesson["slug"] != slug:
        return False
    if r in ("cell", "table"):
        return lesson.get("page") in pages
    return True            # book, or none recorded: its own book


# ---- one unit's checklist ------------------------------------------------------------------------------------------------------

def _live(el, st) -> bool:
    from . import items as I
    return bool(st.get("base")) and not st.get("retired") and not I.working(el, st)


def label_only_rows(st: dict) -> list[str]:
    """Rows with no figure and no row role in a table of figures: a line holding only its first cell (a year line, a heading), or
    only words (a heading printed in two languages at both ends, a units line). What such a line is (section, item, units, note,
    or plain data with no figures) is said with a role, not left to look like data with empty cells."""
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
    """Why the table has no printed header recorded, when someone said the print has none (`dig-a header REF --none "why"`)."""
    why = None
    for e in el.events():
        if e["event"] == "header_none":
            why = e.get("reason") or None
    return why


def faithful_items(slug: str, pages) -> list[str]:
    """What hand-in refuses about the faithful record of the tables on these pages (R1, docs/faithful.md): a table with no printed
    header recorded (and nobody said the print has none), lines with no figure and no row role. The same findings as the refresh
    list's `structure` and `roles` kinds."""
    from . import items as I
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=set(pages)):
        st = el.state()
        if st["rows"] and not st.get("retired") and not I.working(el, st):
            try:            # the table's printed head typed again as lines of the page head, a text or the notes: one copy, the table's
                rep = I.repeats_table(el, st)
            except Exception:          # noqa: BLE001
                rep = {}
            if rep:
                tab = sorted(set(rep.values()))[0]
                out.append(f"{el.ref}: {len(rep)} lines are printed inside the table {tab} (its column heads, typed here again as text: "
                           f"{', '.join(sorted(rep))}). A table's head is recorded once, as the table's printed header (dig-a structure {tab}); "
                           f"take each of these lines out here: dig-a drop {el.ref}/ROW --seen \"where the line is printed (in the table head)\" --reason \"the table's printed head, held by {tab}\"")
        if st["kind"] != "table" or not st["rows"] or st.get("retired") or el.ref.element in SKIP_EL or I.SCRATCH.match(el.ref.element):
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
    return out


# ---- what an agent left on a person's list that its own words settle (kind 'left'): listed at hand-in and in the refresh list ----------

_SUM_SAID = re.compile(r"\badd(s|ed|ing)?( up)? to\b|\bclos(e|es|ed|ing)\b|\bcolumn sums?\b|\bsums? to\b|\btotal (agrees|checks)\b", re.I)
_NOT = re.compile(r"\b(not|no|nor|never|neither|without|unless)\b|n't\b", re.I)


def speaks_of_sum(text: str | None) -> bool:
    """A decision that says a sum closes with its value ('With 545 the column adds to its printed total'), not one that says it does not
    ('no choice closes', 'does not add to')."""
    t = text or ""
    return any(not _NOT.search(t[max(0, m.start() - 30):m.start()]) for m in _SUM_SAID.finditer(t))


def _flat(v) -> str:
    return re.sub(r"[\s   ]", "", str(v if v is not None else ""))


def left_items(el, st: dict) -> list[dict]:
    """What the agent left on a person's list that its own decision settles ({kind, cell, issue, said, command}):
      slip       an open doubt whose why says misprint or rounding and whose value to use is what the cell prints: the agent read the
                 print and judged it, so it is settled as printed (misprint kept; rounding: not an error), not asked of a person;
      sum-claim  an open doubt, or a held cell's suggestion, with a value to use whose decision says a sum closes with it, and no
                 settled-by claim: the claim is what proves it (R82, R89), and dig-a checks it.
    Listed, never refused: the agent looks again before settling (the decision may rest on an earlier reading of the crop)."""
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
    """For hand-in (`harness done`, also with --refresh): left_items of the unit's pages, each with its command. Never a reason to refuse."""
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=set(unit.get("pages") or [])):
        try:
            st = el.state()
            if not _live(el, st):
                continue
            got = left_items(el, st)
        except Exception:          # noqa: BLE001  (one table that cannot be read does not stop the hand-in)
            continue
        for x in got:
            out.append(f"  [{x['kind']}] {el.ref}/{x['cell']} {x['issue']} {x['said']}: {x['command']}")
    return out


def _sum_state(el, i: dict, evs: list) -> str | None:
    """What a sum doubt still needs: 'untried' (dig-a never tried to explain it), 'proposed' (dig-a found one explanation nobody
    has looked at), 'unexplained' (nothing explains it and no agent decided on it since), or None."""
    d = i.get("detail") or {}
    if d.get("norel"):      # raised by hand or a script on a sum dig-a cannot find on the page: nothing to try; any decision answers it
        return None if any(e["event"] in ("decide", "note") and e.get("issue") == i["id"] for e in evs) else "unexplained"
    last_explain = max((e["n"] for e in evs if e["event"] == "explain" and e.get("issue") == i["id"]), default=0)
    looked = any(e["event"] in ("decide", "note") and e.get("issue") == i["id"] and e["n"] > last_explain for e in evs)
    if not d.get("tried"):
        return None if looked and last_explain else "untried"
    if looked:
        return None
    return "proposed" if d.get("explain") else "unexplained"


# ---- the OCR item, stricter (c111, c112): which cells the OCR reads otherwise are worth an agent's look -----------------------------

def _pairs(a: str, b: str) -> list[tuple[str, str]]:
    return [(x, y) for x, y in zip(a, b) if x != y] if len(a) == len(b) else []


_HABITS: dict = {}


def ocr_habits(slug: str) -> dict:
    """The book's own record of digit confusions, {(settled digit, other digit): [ocr_wrong, reading_wrong]}:
      ocr_wrong     a cell the OCR read otherwise that someone checked against the print and kept (as printed, not an error, typed
                    with --seen): the OCR's confusion (Indisch: 3 read as 8)
      reading_wrong a correction made with --seen from one digit to another: the reading's confusion, the kind the OCR item is for.
    Cached per book by the pin sidecars' and logs' signature."""
    from . import pin, viewer
    from .element import all_elements
    import time
    if slug in _HABITS and time.time() - _HABITS[slug][2] < 120:      # one listing reuses it (the signature walk alone cost seconds a table)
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


OCR_HABIT_MIN = 3        # a confusion is the OCR's habit when checked cells show it 3+ times and 3x more often than the reading's


def _one_off(a: str, b: str) -> bool:
    """b is a with one digit dropped or added."""
    if abs(len(a) - len(b)) != 1:
        return False
    lo, hi = (a, b) if len(a) < len(b) else (b, a)
    return any(hi[:i] + hi[i + 1:] == lo for i in range(len(hi)))


def holding_cells(st: dict, dec: bool, tol) -> set:
    """The cells that take part in a sum of the table that holds (dig-a check's relations, at the lines where they match): changing any
    one of them would break it. {(row, col)}."""
    from . import checks
    out = set()
    rows, cols = list(st["rows"]), [c["id"] for c in st["columns"]]
    for r in checks.table_sums(st, dec, tol):
        if r.get("terms"):       # a sum read from recorded totals names its own cells: they are held only when that sum closes
            if r["matches"] == 1:
                out.update((x, y) for x, y, _ in r["terms"]["total"] + r["terms"]["members"]
                           if checks.number((st["rows"].get(x) or {}).get(y), dec) is not None)
            continue
        off = {(b["row"], b["col"]) for b in (r.get("bad") or []) + (r.get("near") or []) + (r.get("rate") or [])}
        if r["axis"] == "rows":
            lines = [(c, [(r["total"], c)] + [(m, c) for m in r["members"]]) for c in cols]
            bad_at = {c for (_, c) in off}
        else:
            lines = [(x, [(x, r["total"])] + [(x, m) for m in r["members"]]) for x in rows]
            bad_at = {x for (x, _) in off}
        for at, cells in lines:
            if at in bad_at:
                continue
            nums = [checks.number((st["rows"].get(x) or {}).get(y), dec) for x, y in cells]
            if nums[0] is None or all(v is None for v in nums[1:]):
                continue
            out.update((x, y) for (x, y), v in zip(cells, nums) if v is not None)
    return out


def _one_off_inside(a: str, b: str) -> bool:
    """b is a with one digit dropped or added inside the figure, not at its first or last place (an OCR box that clips or overruns
    the figure's edge loses or gains a digit there: 0,945 read 0.94, 90 read 908)."""
    if not _one_off(a, b):
        return False
    lo, hi = (a, b) if len(a) < len(b) else (b, a)
    return not (hi[1:] == lo or hi[:-1] == lo)


# The reasons of ocr_worth that rest on evidence that the settled value is the printed one (an engine reads it; the sums hold with it).
# Only these keep a figure off what waits for a person in the viewer (viewer.element_attention); the others (the engines disagree, no
# read of the same length, a word of another figure, a known OCR habit, the line above or below) only spare an agent the item: measured
# on the record's corrections where the OCR was right, they hid ~44% of them (run 20261118T081612-tool-8be3).
OCR_EVIDENCE = ("an engine reads the settled value", "the sums hold with the settled value")


def _parts_read(word: str) -> str:
    """An OCR word as numfmt.reads_parts takes it for ocr_worth: punctuation at its edges dropped (':1.9098700', '2,8258668.'), and a
    colon read where the book prints its thousands mark taken as one ('31:360:6698480'). reads_parts itself stays as strict as pin needs."""
    w = re.sub(r"^[^\w$]+|[^\w$]+$", "", str(word or "").strip())
    return re.sub(r"[:：]", ".", w)


def ocr_worth(c: dict, value: str, engine_words: dict, open_doubt: bool, habits: dict, in_sum: bool = False,
              neighbours: tuple = (), fmt=None) -> tuple[bool, str]:
    """Is a cell the OCR reads otherwise worth an agent's look? (keep, why). Every read of the cell is gathered: the pin's word, each
    engine's word on the box, the close-up second look. Skipped when
      - the cell carries an open doubt (it is being dealt with: c111);
      - any engine (word or close-up) reads the settled value: its digits, or, in a book with part marks (`fmt`), every digit of every
        part with one character where the mark stands (numfmt.reads_parts, on the word with its edge punctuation dropped and ':' as
        the thousands mark: Mappas '262.1168836' for 262.116$836, '18:3628054' for 18.362$054);
      - the cell is in a sum of the table that holds with the settled value (`in_sum`);
      - the engines disagree among themselves on a figure of the same length (a misread by one of them);
      - no read has the settled value's length, unless two reads agree on it (a rule read as 1, a dropped digit by one engine);
      - every digit that differs is a confusion the book's checked cells show to be the OCR's habit (Indisch: 3 read as 8).
    Kept otherwise: the reads agree on one other figure, a confusion the OCR is not known for."""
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
    if in_sum:          # evidence for the value, said before the reasons that rest on the reads alone (the viewer keys on it)
        return False, "the sums hold with the settled value"
    same = sorted({r for r in reads if len(r) == len(d)})
    if len(same) > 1:
        return False, "the engines disagree among themselves"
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
    """{unit id: {"accepted": at of its first done, "refreshed": at of its last refresh or None, "since": the later, "refreshes": n,
    "claimed": the open refresh claim or None}}."""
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


def checklist(slug: str, unit: dict, times: dict | None = None, all_lessons: list | None = None, steps: list | None = None) -> dict:
    """What today's system expects of an accepted unit and it lacks. {unit, pages, accepted, since, step_at, step_now, steps_behind,
    items: [{kind, where, what, why, fix, cells?, lessons?: [{id, words}], mechanical?}], lessons_applied, lessons_checked}."""
    from . import checks, cite, explain, harness as H, pin, reasons, typed as _typed, viewer
    from .element import all_elements
    uid, pages = unit["id"], set(unit.get("pages") or [])
    times = times if times is not None else unit_times(slug)
    t = times.get(uid) or {}
    since = t.get("since")
    steps = project_steps() if steps is None else steps
    items: list[dict] = []

    from . import looked as _Lk
    answered = _Lk.answers(slug)
    stays: list[dict] = []

    def add(kind, where, what, fix, ask=None, check=None, **kw):
        """`ask`: the item is a fact with a question (the page may be right as it is): an agent's recorded answer takes it off the list
        while the fact stays the same (looked.py). `fact` says what the fact is made of (the lines and their words, the part they
        belong to), so the key changes when it does and not when a box moves; without it, the rows or cells named. `check`: what the
        answer claims, checked against the page now (None: it holds; else why not): an answer whose claim fails is asked again."""
        if ask:
            key = _Lk.key_of(ask, where, kw.pop("fact", None) or kw.get("cells") or [])       # `fact`: what the item is about, in words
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
        if CUT.search(f"{where} {what}") or kw.get("clipped"):    # a list cut in the line (or its entries clipped): every entry is kept whole on the item, and the line says how to print it
            kw["every"] = [str(x) for x in (every if every is not None else kw.get("cells") or [])]
            what += f" (every one: dig-a harness refresh-list {slug} {uid} --all)"
        elif every is not None and kw.get("show_every"):        # an item whose entries each carry their own command (left)
            kw["every"] = [str(x) for x in every]
        items.append({"kind": kind, "where": where, "what": what, "why": KIND_WHY[kind], "fix": fix, **kw})

    names_missing, pins_by_page, live = [], {}, []
    lines_by_page: dict = {}
    page_reading: dict = {}
    flat_pages: dict = {}
    tables_unheld: dict = {}
    joins_by_text: dict = {}
    old_dashes: dict = {}
    parts_by_page: dict = {}
    blocks_pages: set = set()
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
        try:                # a table's printed head typed again as lines of the page head or a text: one copy, the table's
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
        try:                # the table's head typed once more as a row
            again = I.rows_that_are_the_head(st)
        except Exception:          # noqa: BLE001
            again = []
        if again:
            try:            # R78: where each such row is printed against the table's head (a fact from the pins), and what an answer claims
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
        try:                # column heads printed inside the body (a block's own periods), left as a line of data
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
        try:                # column heads typed as lines of another part, that the table's own head does not hold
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
        try:                # R81: a text read line by line by the vision model under the old TEXT prompt (it carried the cell rules too)
            from . import blocks as _B
            rd0 = el.reading(st["base"]) if st["kind"] == "text" and st.get("base") else {}
            m0 = rd0.get("method") or {}
            if m0.get("reader") == "vlm" and not _B.is_blocks_reading(rd0) and str(m0.get("prompt_version") or "") < TEXT_AS_PRINTED:
                hy = hyphens_for_dashes(rd0.get("rows") or [], st["rows"])
                if hy:
                    old_dashes[ref] = (str(m0.get("prompt_version") or ""), hy, False)
        except Exception:          # noqa: BLE001
            pass
        try:                # R72/R74: every page has a build (what stands where, in what order, inside what). Has this page's been read?
            from . import blocks as _B, items as _I, pin
            if not _I.rough_layer(el, st) and not (st["kind"] == "text" and _B.is_blocks_reading(el.reading(st["base"]))):
                lines_by_page.setdefault(el.ref.page, []).append(el.ref.element)
                parts_by_page.setdefault(el.ref.page, []).append(str(el.ref))
            if st["kind"] == "text" and _B.is_blocks_reading(el.reading(st["base"])) and whole_page(el.reading(st["base"]).get("box")):
                blocks_pages.add(el.ref.page)          # read whole: a blocks reading of one region says nothing of the page's other texts
                said = {r: v for r, v in (st.get("struct") or {}).items()}
                named = {ref_ for row_, ref_ in _B.held_parts(el.reading(st["base"])) if ref_ and not ("part" in said.get(row_, {}))}
                named |= {v["part"] for v in said.values() if v.get("part")}
                page_reading[el.ref.page] = (str(el.ref), named)
                try:        # line ends where the print breaks a word and the text's join looks wrong ('fol lows', 'produc- tion')
                    from . import lines as _L
                    bad = [(r, L["join"]) for r, ls in (_L.view(el, st).get("lines") or {}).items() for L in ls if L.get("join")]
                    if bad:
                        joins_by_text[str(el.ref)] = bad
                except Exception:          # noqa: BLE001
                    pass
                for r_ in el.reading(st["base"]).get("rows") or []:      # a table the page prints, read as a block, that no part holds
                    if r_.get("role") == "table" and not (said.get(r_["id"], {}).get("part") or r_.get("part")):
                        tables_unheld.setdefault(str(el.ref), []).append((r_["id"], r_.get("box"), str(r_.get("said") or "")[:50]))
                rd_rows = el.reading(st["base"]).get("rows") or []
                try:        # R81: read before running text kept the print's dashes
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
        if is_table and not st.get("header") and not no_header_said(el):
            add("structure", ref, "no printed header recorded",
                f"dig-a structure {ref} --propose > s.txt; check it against the page, edit it; dig-a structure {ref} --apply s.txt --seen \"…\"")
        if is_table:
            lo = label_only_rows(st)
            if lo:
                add("roles", ref, f"{len(lo)} lines hold only a label (first cell) and no row role: {few(lo)}",
                    f"look at each on the print; a line printed across the table: dig-a role {ref}/ROW --as section --wide (or item, total…); "
                    f"a year over the columns: record it in the header or as a section line", cells=lo)
        if st["kind"] in ("table", "text") and st["rows"]:
            side = pin.load(el, st)
            if side is None:
                pins_by_page.setdefault(el.ref.page, []).append(f"{el.ref.element} never pinned")
            elif side["stale"]:
                pins_by_page.setdefault(el.ref.page, []).append(f"{el.ref.element} changed since pinned at v{side.get('version')}")
            elif side["outdated"]:
                pins_by_page.setdefault(el.ref.page, []).append(f"{el.ref.element} pinned by older code (pin {side.get('code', 1)}, now {pin.PIN_CODE})")
            if is_table and side is not None and not side["stale"] and not side["outdated"]:
                # c009: a figure with no box of its own (no word, or only OCR noise) that pin could not fit to its ink either
                nobox = [c for c in side["cells"] if c.get("status") in pin.FIT_STATUSES and c.get("how") != "agent"]
                if nobox:
                    add("pins", ref, f"{len(nobox)} figures with no box of their own (the OCR found none, and none fitted to the ink): "
                        + few(f"{c['row']}/{c['col']}" for c in nobox),
                        f"look at each on the print (dig-a view {ref} --cells); draw a rough box round the figure and let dig-a fit it to "
                        f"the ink: dig-a pin {ref}/ROW/COL --box X0 Y0 X1 Y1 --fit (or --auto --fit: from its row and column)",
                        cells=[f"{c['row']}/{c['col']}" for c in nobox])
            if side is not None and not side["stale"]:      # any pinned element the viewer lists figures of (a contents table too)
                it = ocr_item(el, st)          # every figure the viewer leaves to a person, first put to the agent (ocr_cells)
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
                need = _sum_state(el, i, evs)      # a sum-off doubt an agent or a book's script raised too: explain-sums tries it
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
            clip = lambda t: t if len(t) <= 240 else t[:240] + "…)"          # the line clips each; --all and the brief say it whole
            add("sums", ref, f"{len(sums)} open sum doubts: " + few([clip(x) for x in said_sums], 6, "; "),
                f"dig-a check {ref} (tries misread look-alike digits 3/8 1/4 0/9, a line counted twice or left out; a doubt raised by an agent "
                f"or a script: dig-a explain-sums {slug} --write tries it on the sum it is about); look at the total and its lines "
                f"close up (dig-a view {ref}/ROW); a misread: dig-a fix {ref}/ROW/COL --to … --expect … --seen \"…\" --reason \"…\"; printed so: "
                f"dig-a confirm {ref} --issue iNNN --outcome \"misprint kept\" --why sum-off --evidence close-look --seen \"what is printed\" "
                f"--note \"…\"; explained by a footnote or heading: --outcome \"not an error\" --why false-alarm --evidence footnote --cites fn:N; "
                f"still open: dig-a decide {ref} --issue iNNN --decision \"what you tried\"",
                cells=[i["id"] for i, _ in sums], every=said_sums, clipped=any(clip(x) != x for x in said_sums))
        if is_table:          # a cell of a column of figures that is not a figure ('78!'): the figure check raised nothing on it yet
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
        if is_table:          # R115: a run of figures the reading put a line or more off their labels, not raised by check:slip yet
            try:
                from . import slips as _Sl
                runs = _Sl.of_element(el, st, others=False)
            except Exception:          # noqa: BLE001  (no rough layer for the page: nothing to say)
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
            # an adoption that replaced a machine reading the page shows slipped, with no diagnosis recorded (before R115 the
            # reason was a sentence: 24 of the survey's 35 retypes recorded nothing): the diagnosis is recorded after the fact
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
            except Exception:          # noqa: BLE001  (a reading gone, no rough layer: nothing to say)
                pass
        if is_table:          # R111: figures an agent typed where the vision model read another, and nothing says what is printed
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
    from . import blank as _Bl
    for pg, names in sorted(lines_by_page.items()):     # R74: the page's structure is read, once for the page
        if pg in blocks_pages or (_Bl.said(slug, pg) is not None and _Bl.holds(slug, pg)):     # a page said to print nothing has no build
            continue
        add("build", f"{slug}/p{pg}", f"the build of this page has not been read: it holds {len(names)} part{'s' if len(names) > 1 else ''} "
            f"({few(names, 10)}) and nothing says in what order they are read, what stands inside what, "
            "or what the page prints that none of them holds",
            f"Yours to work out for this page, looking at it (dig-a view {slug}/p{pg}). The outcome asked: the page as a reader takes it in: "
            f"its parts in reading order, with the page's own nesting if it has any (columns, articles, a boxed note, a table with its notes; "
            f"a plain page has none), each recorded part in its place, and whatever is printed that no part holds (running text, headings) "
            f"as blocks. Tools, to use as the page needs, as many times as it needs: dig-a read {slug}/p{pg} --as text --blocks [--box …] "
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
    for tref, (pv, hy, as_blocks) in sorted(old_dashes.items()):       # R81: running text read under the rules for cells
        rs = sorted({r for r, _ in hy})
        add("build", tref, f"{'the page' + chr(39) + 's blocks were' if as_blocks else 'this text was'} read before running text was written with the print's own characters (reading prompt "
            f"{pv or 'older'}; the rules for a table's cells were given for text too): {len(hy)} place{'s' if len(hy) > 1 else ''} where a "
            f"lone hyphen stands as a dash would: " + few((f"{r} '{w}'" for r, w in hy), 6, "; ")
            + f". Leader dots may be shortened or dropped in the same {'blocks' if as_blocks else 'lines'} (nothing to compare them with but the page)",
            f"look at the page (dig-a view {tref}/ROW; a part read line by line on the page holds the print's own characters). Where the "
            f"print has a dash (— or –) or leader dots, correct it: dig-a fix {tref}/ROW/text \"…the whole {'block' if as_blocks else 'line'} as printed…\" "
            f"--seen \"what is printed\"; or read it again (dig-a reread {tref}{' --blocks' if as_blocks else ''}) and keep the better reading. A hyphen the "
            f"print has stays", cells=rs, ask="dash-as-hyphen", fact=[f"{r}:{w}" for r, w in hy])
    for pg, (tref, first, last, n) in sorted(flat_pages.items()):       # nobody has said how this page is built
        add("build", f"{slug}/p{pg}", f"is this page really one flat run? Its reading gives {n} blocks one after the other with no groups, and "
            "nobody has looked at whether that is how the page is built",
            f"look at the page (dig-a view {slug}/p{pg}). If it is printed in columns, or has articles, a boxed part, a table with its notes: say "
            f"the groups (dig-a block {tref}/bNNN --in \"left column\" --through bNNN, once per group; groups inside groups joined by '>'), or "
            f"read it again with a hint of what you see (dig-a reread {tref} --blocks --hint \"…\") and keep the better reading. If it is one "
            f"plain run, say so: dig-a block {tref}/{first} --in - --through {last} --reason \"one run: no columns or groups on this page\"")
    for pg, (tref, named) in sorted(page_reading.items()):       # a part the build places once, printed in several places: a fact for the agent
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
    for pg, (tref, named) in sorted(page_reading.items()):       # R104: lines of a part the build places line by line and leaves out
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
    for pg, (tref, named) in sorted(page_reading.items()):       # R78: the build's places and blocks against what the parts hold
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
    for pg, (tref, named) in sorted(page_reading.items()):       # the page was read for its build, but the reading leaves parts out
        loose = [r for r in parts_by_page.get(pg, []) if r not in named]
        if loose:
            add("build", f"{slug}/p{pg}", f"the page's reading ({tref.split('/')[-1]}) does not say where {len(loose)} of its tables or figures stand "
                f"({', '.join(r.split('/')[-1] for r in loose)}): they hang beside the page's build, not in it",
                f"look at the page (dig-a view {slug}/p{pg}; dig-a show {tref}). Yours to choose: read the page again (dig-a reread {tref} --blocks "
                f"[--hint \"…\"]; the model is told the page's tables by name and says which block is which; answers differ, so a second ask "
                f"often does it), or say it yourself: dig-a block {tref}/bNNN --part tNN [--in \"group\"]. Also judge the page's build as read: "
                f"if you see columns, articles or boxed parts and the reading gives one flat run, read again with a hint or say the groups "
                f"(dig-a block … --in \"left column\" --through bNNN)", cells=[r.split("/")[-1] for r in loose])
    for pg, what in sorted(pins_by_page.items()):      # one item a page: `dig-a pin SLUG/pN` pins every element on it, heads and footnotes too
        els = [w.split()[0] for w in what]
        add("pins", f"{slug}/p{pg}", "; ".join(what), f"dig-a pin {slug}/p{pg} --by NAME (every element on the page: tables, and heads, notes and "
            f"footnotes line by line; one element: " + ", ".join(f"dig-a pin {slug}/p{pg}/{e}" for e in els)
            + f"); the page is OCRed first if it has no word boxes", mechanical=True, cells=els)
    try:            # R55: footnotes that speak of an area or territory with no coverage note (`coverage-note --backfill` structures the plain ones)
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
    from . import printrefs          # R69: printed references with no target (footnote marks leading nowhere, "see Table 12" unlinked)
    for el in live:                  # a mark that leads to a note only by a guess of the tool's: said, for the agent to settle
        try:
            st_ = el.state()
            if st_.get("kind") != "table" or cite.FN_EL.match(el.ref.element or ""):
                continue                    # the notes themselves: a note's own leading mark is not a mark that points to it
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
        if twice:          # a key held twice: set aside, and again in the cell's text ('269[4) *]' with the key '4) *')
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
    pic, plc = picture_items(slug, pages), placement_items(slug, pages)
    if pic:
        add("pictures", ", ".join(sorted({x.split(": ")[0] for x in pic}))[:200], f"{len(pic)} pictures with no record or a box that does not fit: "
            + few(pic, 4, "; "),
            f"look at each (dig-a view REF --cells; dig-a pictures {slug} --page N --check) and box it where its ink is: dig-a pin REF "
            f"--from-file FILE with \"figures\" for the cell, in order", cells=pic)
    if plc:
        add("placement", ", ".join(sorted({x.split(": ")[0] for x in plc}))[:200], f"{len(plc)} placement faults: " + few(plc, 4, "; "),
            "box or re-box them any way you like (dig-a pin REF --from-file FILE; a null box with \"why\" where nothing can be boxed), look "
            "(dig-a view REF --cells) and record it (dig-a pin REF --reviewed \"what you looked at\")", cells=plc)
    for ref_, hs in header_part_items(slug, pages):      # R78: head cells boxed on part of their print: a fact, answerable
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
    from . import items as I        # R61: an element in no item (units accepted before the structure was required)
    no_item = [p.split(" ", 1)[0] for p in I.problems(live)]
    if no_item:
        add("items", few(no_item, 6), f"{len(no_item)} elements part of no item (entry, article, table, section, page furniture)",
            f"decide from the print what things your pages hold (the map may have them: dig-a map {slug}); dig-a map-add {slug} --kind KIND "
            f"--title \"…\" --pdf-pages N … [--parent mNNN] --basis \"…\" once per new item, then dig-a part REF --of mNNN --as ROLE for each element",
            cells=no_item)
    for it in waits_items(slug, pages):       # R110: doubts whose place elsewhere is read now; doubts that say one would settle them
        add(**it)
    for it in facts_items(slug, pages):       # R114: open doubts whose decision is a paragraph with no fields
        add(**it)
    for c in H.unit_comments(slug, unit):
        add("comments", f"p{c.get('page')} {c.get('ref') or ''}".strip(), f"comment {c['id']}: {' '.join(str(c.get('text') or '').split())[:200]}",
            f"act on it and answer: dig-a comments {slug} --answer {c['id']} --text \"…\" (cause first: AGENTS.md)")
    # lessons since the unit was accepted (or last refreshed)
    all_lessons = lessons() if all_lessons is None else all_lessons
    applied, checked, fixes = [], [], []
    kinds_here = {}
    for it in items:
        kinds_here.setdefault(it["kind"], []).append(it)
    for L in all_lessons:
        if not reaches(L, slug, pages, since):
            continue
        hit = [k for k in L["kinds"] if k in kinds_here]
        if L["source"] == "complaint":      # a tool fault an agent filed: fixed since, redoing the item takes the fix; never an item itself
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
            checked.append(L["id"])     # about kinds this unit has no gap of: decided not to apply
    acc_step = version_at(t.get("accepted"), steps)
    since_step = version_at(since, steps)
    return {"slug": slug, "unit": uid, "title": unit.get("title", ""), "pages": sorted(pages), "accepted": t.get("accepted"),
            "refreshed": t.get("refreshed"), "refreshes": t.get("refreshes", 0), "refreshed_system": t.get("refreshed_system"),
            "since": since, "step_accepted": acc_step, "step_since": since_step, "step_now": len(steps),
            "steps_behind": len(steps) - since_step, "items": items, "counts": _counts(items), "stays": stays,
            "lessons_applied": sorted(set(applied)), "lessons_not_applying": sorted(set(checked)), "tool_fixes": sorted(set(fixes)),
            "claimed": (t.get("claimed") or {}).get("by")}



def waits_items(slug: str, pages, ctx: dict | None = None) -> list[dict]:
    """R110, as add() arguments, per element: (1) open doubts that wait on a place elsewhere in the book that is read since the wait was
    recorded and that nobody decided again since (they come back: the place may settle them now); (2) open doubts whose words say print
    elsewhere would settle them and that record no place (the doubts left before R110): find the place, read it, or record it."""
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
        """The map's first entries for the doubt's row (waits.map_for): a place to look first, not an answer."""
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
    """R114: open doubts whose latest decision is an agent's paragraph (longer than facts.MAX_TEXT) and records no fields: {ref, issue, row,
    col, text, use}. dig-a's own decisions (a fix overruled, a check) are not listed: their words are dig-a's."""
    from . import facts
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=pages):
        for i in el.state()["issues"].values():
            t = " ".join(str(i.get("decision") or "").split())
            if (i.get("open") and len(t) > facts.MAX_TEXT and not i.get("fact")
                    and not str(i.get("decided_by") or "").startswith(("dig-a", "folio "))):
                out.append({"ref": str(el.ref), "issue": i["id"], "row": i.get("row"), "col": i.get("col"), "text": t, "use": i.get("use")})
    return out


def facts_items(slug: str, pages) -> list[dict]:
    """R114, as add() arguments, per element: the open doubts whose decision is a paragraph. The agent says it again as fields
    (decide --issue … with --relation, --same, --crop, --read, --candidates, --settled-by and a short --decision); where no field holds
    it, it answers the item (`dig-a looked`) saying why."""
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


def waits_lines(slug: str, unit: dict) -> list[str]:
    """Hand-in (`harness done`, also --refresh): the waits items of the unit's pages, one line per doubt; never a reason to refuse."""
    out = []
    for it in waits_items(slug, set(unit.get("pages") or [])):
        out += [f"  {it['where']} {x}" for x in it["every"]]
    return out


def held_items(slug: str, pages, answered: dict | None = None, stays: list | None = None) -> list[dict]:
    """R77: per page of the unit that no left_out entry names, from coverage by place (as add() arguments): the lines hand-in refuses
    (no part holds them where they are printed), the lines a part standing on another part's print claims (misplaced, not refused),
    and a page whose words the OCR is unsure of (not checked). Each line has its own key (`keys`), so an agent answers one line with
    `dig-a looked`; a line answered stands (in `stays`) while it says the same. A page with no word boxes yet is not read here (the
    gate reads it at hand-in)."""
    from . import blank as Bl, coverage as C, harness as H, looked as Lk
    answered = Lk.answers(slug) if answered is None else answered
    stays = [] if stays is None else stays
    named = H.left_out_pages(slug)
    out = []
    said_blank = Bl.statements(slug)
    for p in sorted(set(pages) - named):
        if p in said_blank and Bl.holds(slug, p):       # said to print nothing, and it still does: no lines to hold
            continue
        try:
            r = C.page(slug, p)
        except Exception:          # noqa: BLE001  (a page coverage cannot read is not listed here; the gate says it at hand-in)
            continue
        if not r.get("available"):
            continue
        where = f"{r['slug']}/p{p}"
        look = (f"dig-a looked {where} --item KEY --seen \"what is printed there\" --because \"why it is right as it stands\" (one line, "
                f"its KEY above; asked again only if the line reads otherwise)")
        claim = (f"answer it, saying what holds it, which dig-a checks: dig-a looked {where} --item KEY --held-by PART/ROW[/COL] [--held-by …] "
                 f"(the units that, together, spell the line, in reading order) --seen \"what is printed there\" --because \"…\"; or, a line "
                 f"that is no print at all (show-through of the next leaf, a stain, an OCR invention): --not-print \"what it is\" instead of "
                 f"--held-by")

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
        lost, done = C.answered(slug, r)          # an answer stands only if it names what holds the line and that holds, or says not print
        for u, a in done:
            stays.append({"kind": "held", "where": where, "key": u["key"], "by": a.get("by"),
                          "what": (f"said not print ({a['not_print']}): '{u['text'][:120]}'" if a.get("not_print") else
                                   f"held by {', '.join(a.get('held_by') or [])}: '{u['text'][:120]}'"),
                          "because": (f"held by {', '.join(a['held_by'])}: " if a.get("held_by") else f"not print ({a.get('not_print')}): ")
                          + str(a.get("because") or "")})
        if lost:
            out.append({"kind": "held", "where": where,
                        "what": f"{len(lost)} printed lines no part holds where they are printed: "
                                + few((f"y≈{u['y']}‰ '{u['text'][:70]}' [{u['key']}]" + (f" (asked again: {u['asked_again']})"
                                            if u.get("asked_again") else "") for u in lost), 8, "; "),
                        "every": [f"y≈{u['y']}‰ '{u['text'][:120]}' [{u['key']}]" for u in lost],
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
    """R78: where a part read line by line and the page's blocks reading (the vision model's paragraphs) claim the same printed lines,
    what each holds and what retiring the line-faithful part would lose (witness.would_lose), so the fact is in front of the agent
    before it retires anything. '' when no such pair is among the lines."""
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
    """Pictures of the pages that today's system would refuse (R62): a ▣ in a text with no record, a record whose place in the text is
    gone, a box that cuts its ink or takes in a neighbour's. Pictures still written as look-alike characters cannot be found from the
    record: that is a lesson, not an item."""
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
            except Exception:          # noqa: BLE001  (no scan on this machine: the boxes are judged where the scan is)
                pass
    return out


def header_part_items(slug: str, pages) -> list[tuple[str, list[dict]]]:
    """[(element, [head cells boxed on part of their print])] on the pages (pin.placement `header_small`)."""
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


def placement_items(slug: str, pages) -> list[str]:
    """Placement faults on the pages (placement is asked of every unit handed in, R24): what `harness done` refuses
    today, on units accepted before it did."""
    from . import items as I, pin as P
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=set(pages)):
        if not el.state()["rows"] or el.state().get("retired") or I.working(el):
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
    """holding_cells, kept per element and content (mining a table's sums is the slow part of a listing: 80 of 97 s on Indisch) in
    cache/SLUG/holding.json, keyed by the element and its content's fingerprint."""
    from . import pin
    path = lib.cache_dir(el.ref.slug) / "holding.json"
    key = f"{el.ref}|{pin.fingerprint(st)}|{dec}|{tol}"
    try:
        memo = lib.read_json(path) or {}
    except Exception:          # noqa: BLE001
        memo = {}
    if key in memo:
        return {tuple(x) for x in memo[key]}
    try:
        held = holding_cells(st, dec, tol)
    except Exception:          # noqa: BLE001  (a table the sums cannot read: no arithmetic says)
        held = set()
    memo = {k: v for k, v in memo.items() if not k.startswith(f"{el.ref}|")}
    memo[key] = sorted(held)
    try:
        lib.write_json(path, memo)
    except Exception:          # noqa: BLE001  (a cache that cannot be written is only slower)
        pass
    return held


def ocr_filter(el, st: dict, off: list[dict], whys: dict | None = None, habits: dict | None = None,
               said: dict | None = None) -> tuple[list[dict], dict]:
    """The cells of `off` worth a look (ocr_worth), and the skipped ones counted by why. `whys`, when given, is filled with each
    skipped cell's reason, {(row, col): why} (the viewer lists such a cell for information, not as waiting for a person); `said` with
    every cell's, kept or skipped. `habits`: the book's OCR habits when the caller has them, or {} to do without (they cost a walk of
    the whole book; the two reasons that are evidence of the value, refresh.OCR_EVIDENCE, are tested before them)."""
    from . import words
    from .viewer import _word_at
    if not off:
        return off, {}
    habits = ocr_habits(el.ref.slug) if habits is None else habits
    got = words.load_words(el.ref.slug, el.ref.page) or {"engines": {}}
    opened = {(i.get("row"), i.get("col")) for i in st["issues"].values() if i["open"]}
    src = lib.source(el.ref.slug)
    dec, tol = numfmt.of(el.ref.slug), src.get("sum_tolerance")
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


RAISED_KEY = "the OCR read only the raised key"


def ocr_cells(el, st: dict, habits: dict | None = None) -> list[tuple[dict, str]]:
    """The figures of a table the page's OCR reads otherwise that wait for a person's look in the viewer (viewer.element_attention:
    kind 'figure', not checked, no doubt on it, not kept for information), each with a hint for the agent: [(pin cell, why)]. The same
    rule as the viewer, so every such figure is put to the unit's agent before a person sees it: a figure is spared only for a reason
    that is evidence of the settled value (OCR_EVIDENCE); the others of ocr_worth (no read of the same length, the engines disagree, a
    word of another figure, the line above or below, a known confusion) only say what dig-a makes of the OCR's reading. Where the OCR's
    word is the cell's footnote key alone (a key printed before the figure, 'k) ', or one set aside by the reading), the hint says
    RAISED_KEY (FAO: ¹⁰(4) read as '10'). [] when the pin is missing or stale (pins lists those)."""
    from . import pin, viewer
    side = pin.load(el, st)
    if side is None or side["stale"]:
        return []
    att, _ = viewer.element_attention(el)
    wait = {(e["row"], e["col"]) for e in att if e["kind"] == "figure" and not e.get("done") and not e.get("informed")}
    cells = [c for c in side["cells"] if (c["row"], c["col"]) in wait]
    if not cells:
        return []
    said: dict = {}
    try:
        ocr_filter(el, st, cells, habits=habits, said=said)
    except Exception:          # noqa: BLE001  (a rule that cannot run hides nothing: the figure is listed without a hint)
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
    """The refresh list's 'ocr' item of one table ({what, fix, cells}), or None: ocr_cells, said for the agent."""
    got = ocr_cells(el, st, habits)
    if not got:
        return None
    ref = str(el.ref)
    show = [f"{c['row']}/{c['col']} {(st['rows'].get(c['row']) or {}).get(c['col'])!r}" + (f" OCR {c['token']!r}" if c.get("token") else "")
            + f" ({why})" for c, why in got]
    return {"what": f"{len(got)} cells the OCR reads otherwise, never checked against the print: " + few(show, 8, "; "),
            "every": show,
            "fix": f"look at each on the print (dig-a view {ref} --cells; the hint in brackets is what dig-a makes of the OCR's reading, "
                   f"not evidence: unchecked, each waits for a person in the viewer). Printed as settled: dig-a confirm {ref}/ROW/COL "
                   f"--seen \"…\" --outcome \"as printed\" --no-doubt --evidence close-look (no doubt needs raising first: the check is "
                   f"recorded on the cell). Otherwise: dig-a fix {ref}/ROW/COL --to … --expect … --seen \"…\" --reason \"…\"",
            "cells": [f"{c['row']}/{c['col']}" for c, _ in got]}


def ocr_lines(slug: str, unit: dict) -> list[str]:
    """For hand-in (`harness done`, also with --refresh): the 'ocr' items of the unit's tables, as the refresh list says them."""
    from .element import all_elements
    out = []
    for el in all_elements(slug, pages=set(unit.get("pages") or [])):
        try:
            st = el.state()
            if not (_live(el, st) and st["kind"] in ("table", "text") and st["rows"]):     # as checklist: a contents table too
                continue
            it = ocr_item(el, st)
        except Exception:          # noqa: BLE001  (one table that cannot be read does not stop the hand-in)
            continue
        if it:
            out.append(f"  [ocr] {el.ref}: {it['what']}" + (":" if every_line(it) else ""))
            out += [f"      {x}" for x in every_line(it)]       # every cell, not the first few (c228, c230)
    return out


def _counts(items: list[dict]) -> dict:
    n = {}
    for it in items:
        n[it["kind"]] = n.get(it["kind"], 0) + 1
    return n


def book(slug: str, only: str | None = None) -> list[dict]:
    """The checklist of every accepted unit of a book (or one), ordered: the oldest system first, then the most items."""
    from . import harness as H
    _, st, _ = H.state(slug)
    times, L, steps = unit_times(slug), lessons(), project_steps()
    cu = catch_up_steps(slug)
    out = []
    for uid, u in st.items():
        if u["unit"].get("kind") == "plan" or (only and uid != only):
            continue
        if u["state"] != "done" and not (only and uid == only):
            continue
        c = checklist(slug, u["unit"], times, L, steps)
        c["behind"] = behind(c, cu)
        out.append(c)
    out.sort(key=lambda c: (c["step_since"], c["since"] or "", -len(c["items"])))
    return out


def up_to_date(c: dict) -> bool:
    return not c["items"]


def summary(cls: list[dict]) -> dict:
    """Per book: units, up to date, stale, items by kind, units refreshed."""
    n = {"units": len(cls), "up_to_date": sum(1 for c in cls if up_to_date(c)), "stale": sum(1 for c in cls if not up_to_date(c)),
         "items": sum(len(c["items"]) for c in cls), "refreshed": sum(1 for c in cls if c["refreshes"]), "by_kind": {},
         "mechanical": sum(1 for c in cls for it in c["items"] if it.get("mechanical")),
         "with_lessons": sum(1 for c in cls if any(it.get("lessons") for it in c["items"]))}
    for c in cls:
        for k, v in c["counts"].items():
            n["by_kind"][k] = n["by_kind"].get(k, 0) + v
    return n


# ---- the brief ------------------------------------------------------------------------------------------------------------------

def brief(slug: str, c: dict) -> str:
    """The refresh brief: the checklist and the minimum rules. AGENTS.md still applies."""
    from . import harness as H
    uid = c["unit"]
    pages = c["pages"]
    # the unit's title is left out: it was written for the first read ("type it from crops") and would send a refresh agent to redo it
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
        if ev:          # the brief names every one (c230, c231): the line above names only the first few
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
              "table or a correction without --seen, and records the unit as up to date with today's system and what is left.",
              "Do not edit events.jsonl or readings by hand, do not change dig-a's code, do not commit."]
    return "\n".join(lines)


# ---- finishing a refresh --------------------------------------------------------------------------------------------------------

def changes_since(slug: str, unit: dict, at: str) -> dict:
    """What happened to the unit's elements since `at` (the refresh claim): corrections (with and without --seen), adopts, drops, retires."""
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
                if not e.get("seen"):
                    out["unseen"].append(rec)
            elif e["event"] == "adopt" and any(x["event"] == "adopt" and str(x.get("at") or "") < at for x in el.events()):
                out["adopted"].append(str(el.ref))
            elif e["event"] == "drop":
                out["dropped"].append(f"{el.ref}/{e.get('row')}")
            elif e["event"] == "retire":
                out["retired"].append(str(el.ref))
    return out


def refresh_problems(ch: dict) -> list[str]:
    p = []
    # R74: a refresh is a unit run that starts from the work done. A new reading adopted over the old one is allowed (the adopt event
    # carries its reason, and the corrections made since are carried or compared by `dig-a adopt`); it is said in the report, not refused.
    if ch["unseen"]:
        p.append("corrections without --seen (what is printed): " + "; ".join(ch["unseen"][:5]))
    return p


def costs(slug: str) -> dict:
    """Refresh runs against first reads, from harness-log.jsonl (minutes: claim to finish) and costs.jsonl (rows `kind: refresh`)."""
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
