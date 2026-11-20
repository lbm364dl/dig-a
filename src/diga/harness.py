"""The project harness: runs a book harness.

A book harness (library/sources/<slug>/harness.toml) is written by the agent that did the
"decide how" step for that book. It names the units of work (one table, one section), the
method and the checks. This module is the same for every book. It hands out one unit per
agent with its brief, accepts a unit only when mechanical checks pass, and between waves
refuses new work until the improvement step has been recorded.

State lives beside the harness in harness-log.jsonl (append-only): claimed, done, rejected,
improved. Nothing here reads a page or calls a model.
"""
from __future__ import annotations

import os
import subprocess
import time
import tomllib
from pathlib import Path

import re

from . import lib
from .element import Element, all_elements

TEMPLATE = '''# Book harness for {slug}. Draft: the first unit, `plan`, is the survey that makes it ready.

[book]
slug = "{slug}"
purpose = "what the data is for, so 'good enough' can be judged"
wave = 4                         # units handed out before an improvement step is required

[plan]
status = "draft"                 # the plan unit sets "ready" when the checks in docs/harness.md pass
surveyed = ""                    # what was looked at: contents, which pages, which layouts
tried = []                       # names of entries in method/experiments.toml, each with a result

[method]                         # how a unit is read; an agent may deviate and must say why
summary = ""
brief = ""                       # file beside the source: what an agent needs for one unit
readings = 1

[done]                           # checked mechanically before a unit is accepted; always checked, with no key here: every element
                                 # named (R46) and part of an item, the page's structure (R61: an entry, article, table, page furniture)
no_open_issues_without_decision = true
coverage_no_unheld_lines = true
pin = false                      # true: every table must be pinned at its current version (dig-a ocr, dig-a pin)
checks = []                      # shell commands; {{slug}} {{first}} {{last}} {{pages}} {{elements}} {{refs}} substituted; must exit 0

[[unit]]
id = "plan"
title = "Survey the book and make this harness ready"
pages = []
kind = "plan"
'''

PLAN_BRIEF = """You own the plan unit of the book `{slug}`: turn its draft harness into a ready one. This is real work on the book.

1. Find your way: `dig-a sheet`, `dig-a skim`, the contents and index pages read into the map (`dig-a read … --as contents`, `dig-a map-from`), anchors between printed and pdf pages (`dig-a page`, `dig-a anchor`).
2. Decide what the units are for the purpose in [book].purpose (the map's entries are also the items, R61: the things a reader names, an article, an entry, a table, a section, that each unit's elements are made parts of; entries that are articles or sections are worth having in the map before units start): one table, a group of small tables sharing pages, a section. List every one as a [[unit]] with id, title and pdf pages (resolve them with `dig-a map-resolve`).
3. Look at pages of every distinct layout you find. On 2-4 representative pages try at least two ways of reading (cheapest first, docs/readers.md), compare every cell of at least one page with crops yourself, and count errors by kind and time. Record each in method/experiments.toml with its result.
3a. How does the book print its figures? A decimal comma, thousands marks, a sign that splits a figure (the cifrão in 14.081$260), a dash for no cents: declare it once, `dig-a numbers {slug} --set JSON --basis "pages"` (docs/numbers.md), and see that its cells read (`dig-a numbers {slug} --page N`) before you check or pin. A figure dig-a cannot read is text to its checks, pin and coverage: declare, do not script around it.
3b. Before choosing, read what the other books learned: `dig-a lessons` lists every book's lessons and experiment results (`dig-a lessons "<topic>"` to search: boxes, spreads, two-panel, footnote keys, totals, clipped digits…). In your report say which lessons you adopt and tested here, which you will test, and which do not apply. Never copy a method untested: each book is a different story.
4. Choose the method; write method/*.toml (short), [method] summary and a brief file for the units (as short as the iia-1938-39 one), [done] checks if you wrote a check that exits non-zero on failure, [plan] surveyed and tried; set [plan] status = "ready".
5. Settle the pages you tried, as any unit would be.

`dig-a harness done {slug} plan --report FILE` accepts only when: the map has entries, every unit has pages, every name in [plan] tried has a result, [method] summary and brief are filled and the brief file exists; and (R57) every trial page is settled (each element has a base, each open doubt a decision), each tried experiment has pages (`pages = [...]`), numbers in its result and a cost (`time = "..."` or `calls = N`), every pdf page is in exactly one unit or left out (`dig-a left-out`; pages two units split in [plan] shared = [...]), every volume and part of the map has an anchor (or [plan] no_anchor.mNNN = "why"), and the report has a line each for the lessons adopted, tested and rejected.
A claim that dig-a cannot do something is checked in its code and docs first (`grep -rn ... src/diga docs`, `dig-a COMMAND --help`), and the report says what was checked."""


def path(slug):
    return lib.source_dir(slug) / "harness.toml"


def log_path(slug):
    return lib.source_dir(slug) / "harness-log.jsonl"


def load(slug):
    p = path(slug)
    if not p.exists():
        raise lib.FolioError(f"{slug} has no harness: dig-a harness init {slug}, after the 'decide how' step")
    # someone may be writing the file just now (edits go to a temp file and are renamed, but a plain write can still be caught half done)
    for attempt in range(5):
        try:
            return tomllib.loads(p.read_text())
        except tomllib.TOMLDecodeError as e:
            if attempt == 4:
                raise lib.FolioError(f"{p} does not parse ({e}); if someone is editing it, try again in a moment")
            time.sleep(0.4)


def events(slug):
    return lib.read_jsonl(log_path(slug))


def state(slug):
    """Each unit's state from the log: todo, claimed (by whom), done, or rejected (back to todo)."""
    h = load(slug)
    st = {u["id"]: {"unit": u, "state": "done" if u.get("settled_by") else "todo", "by": u.get("settled_by")} for u in h["unit"]}
    waves_done, since_improve = 0, 0
    for e in events(slug):
        u = st.get(e.get("unit"))
        if e["event"] == "claimed" and u:
            u.update(state="claimed", by=e["by"], at=e["at"])
        elif e["event"] == "done" and u:
            u.update(state="done", by=e["by"], at=e["at"], report=e.get("report"))
            since_improve += 1
        elif e["event"] == "rejected" and u:
            u.update(state="todo", why=e["why"])
        elif e["event"] == "released" and u:
            u.update(state="todo")
        elif e["event"] == "improved":
            waves_done += 1
            since_improve = 0
    return h, st, since_improve


ITEMS_GONE = ("[done] items = false is no longer a setting: the structure (every element part of an item, R61) is always part of "
              "hand-in, like names and coverage. Remove the `items` line from [done] in harness.toml")


def structure_bound(slug, unit, fresh: bool) -> bool:
    """R61: is this unit held to the structure (every element part of an item)? Always for work handed in now (`harness done`, a trial);
    for a unit accepted before, only if it was accepted under the structure check (its `done` event says `structure`): units accepted
    before the check are not reopened or failed by it (a recheck, a refresh), they are left as they were."""
    mine = [e for e in events(slug) if e.get("unit") == unit.get("id") and e.get("event") in ("done", "rejected", "released", "claimed")]
    accepted_now = mine[-1]["event"] == "done" if mine else bool(unit.get("settled_by"))
    if not accepted_now:                # being handed in now (or never handed in: a recheck of it has nothing to hold)
        return fresh
    return bool(mine and mine[-1].get("structure"))


PLACED_GONE = ("[done] placed = false is no longer a setting: placement (every cell boxed or said why not, the boxes looked at, R65) "
               "is always part of hand-in. Remove the `placed` line from [done] in harness.toml")


def _bound(slug, unit, fresh: bool, flag: str) -> bool:
    mine = [e for e in events(slug) if e.get("unit") == unit.get("id") and e.get("event") in ("done", "rejected", "released", "claimed")]
    accepted_now = mine[-1]["event"] == "done" if mine else bool(unit.get("settled_by"))
    if not accepted_now:                # being handed in now (or never handed in: a recheck of it has nothing to hold)
        return fresh
    return bool(mine and mine[-1].get(flag))


def faithful_bound(slug, unit, fresh: bool) -> bool:
    """R1/R68: is this unit held to the faithful record (every table's printed header recorded, lines with no figure given a role)?
    Always for work handed in now; a unit accepted before only if its `done` event says `faithful` (the refresh kinds `structure`
    and `roles` are how the others catch up)."""
    return _bound(slug, unit, fresh, "faithful")


def placement_bound(slug, unit, fresh: bool) -> bool:
    """R65: is this unit held to placement as its outcome (every cell boxed or said why not, no box far too small, too large or off the
    grid of its table, the boxes looked at)? Like the structure: always for work handed in now; for a unit accepted before, only if its
    `done` event says `placement` (the refresh list's `placement` kind is how the others catch up). `[done] placed` is not a setting."""
    return _bound(slug, unit, fresh, "placement")


def refs_bound(slug, unit, fresh: bool) -> bool:
    """R69: is this unit held to its printed references (every footnote mark, every reference in the text and every one recorded on its
    pages has a target: a footnote line or element wherever in the book it is printed, a page, another work, or none with why)? Like the
    structure: always for work handed in now; for a unit accepted before, only if its `done` event says `refs` (the refresh kind `refs`
    is how the others catch up)."""
    return _bound(slug, unit, fresh, "refs")


def wave_of(h) -> int:
    """Units between two improvement steps: the book's `[book] wave` (4 where it says none), or DIGA_WAVE for this process (a book
    whose method is settled can take more at a time)."""
    return max(1, int(os.environ.get("DIGA_WAVE") or h["book"].get("wave", 4)))


def gate(slug):
    """None if new work may be handed out, else why not."""
    h, st, since = state(slug)
    if (h.get("done") or {}).get("items") is False:
        return ITEMS_GONE + " before more work."
    if (h.get("done") or {}).get("placed") is False:
        return PLACED_GONE + " before more work."
    plan = st.get("plan")
    if plan and plan["state"] != "done" and h.get("plan", {}).get("status") != "ready":
        return None if plan["state"] == "todo" else "the plan unit is being worked: no other unit until the harness is ready"
    wave = wave_of(h)
    if since >= wave:
        return (f"{since} units done since the last improvement step (wave = {wave}). Before more work: run "
                f"`dig-a quality {slug}`, read the reports in harness-log.jsonl, try one improvement or answer one open "
                f"entry in method/experiments.toml, then `dig-a harness improve {slug} --what \"…\" --result \"…\"`.")
    return None


BRIEF_WARN_BYTES = 16000


def brief_size_note(slug, h):
    """A warning when the book's brief file has grown past BRIEF_WARN_BYTES (every unit reads all of it: Indisch 45 KB, French 26 KB
    of 'Lessons of wave N' blocks appended step after step), else None."""
    b = lib.source_dir(slug) / h.get("method", {}).get("brief", "")
    if not b.is_file() or b.stat().st_size <= BRIEF_WARN_BYTES:
        return None
    n = len(re.findall(r"^Lessons of wave", b.read_text(), re.M))
    return (f"The brief {b.name} is {b.stat().st_size // 1000} KB ({n} 'Lessons of wave' blocks; the warning starts at {BRIEF_WARN_BYTES // 1000} KB). "
            "At the book's improvement step fold lessons into the brief's own sections (a rule once, in the section it belongs to, "
            "dropping what a tool or check now does) instead of appending a block; keep the brief under that size.")


def brief(slug, unit, h):
    if unit.get("kind") == "plan":
        return PLAN_BRIEF.format(slug=slug) + "\n\nFinish with: dig-a harness done " + slug + " plan --report <file> --by <you>."
    src = lib.source_dir(slug)
    b = src / h["method"].get("brief", "")
    pages = unit["pages"]
    lines = [f"You own one unit of work in the book `{slug}`, with the tool dig-a (repository {lib.home().parent}).",
             f"Unit {unit['id']}: {unit.get('title', '')}; pdf pages {pages[0]}-{pages[-1]}; " + (f"element name `{unit['element']}`." if unit.get("element") else "element names: as the brief says (by table number, e.g. t175, where a page holds several tables).") + "",
             "Read first: AGENTS.md and the docs it points to; this book's method/ files; `dig-a notes " + slug + "`.",
             f"How this book has been read so far (a default that worked on earlier pages, not a rule: use any way that gets your pages "
             f"right, including scripts of your own in your run folder, and say in the report what you did instead and why): "
             f"{h['method'].get('summary', '')}"]
    if b.is_file():
        note = brief_size_note(slug, h)
        lines += ["", f"The book's brief ({b.name}):"] + ([f"[dig-a: {note} Until then, the sections before the 'Lessons of wave' blocks are the rules; the blocks are history to search, not to read through.]"] if note else []) + [b.read_text().strip()]
    held = already_held(slug, pages)
    if held:
        lines += ["", "Already on your pages (read or settled before this unit; compare and settle, do not read again; `dig-a show` them): " + "; ".join(held)]
    from . import printrefs
    others = printrefs.made_for_others(slug, pages)
    if others:
        lines += ["", "On your pages, elements that references printed elsewhere point at (made, or to be made, by the unit of those pages: "
                  "keep them, check them as your own, do not make them again): " + "; ".join(others)]
    done_units = [e for e in events(slug) if e["event"] == "done" and e["unit"] != "plan"]
    if done_units:
        units_by_id = {u["id"]: u for u in h.get("unit", [])}
        recent = [units_by_id[e["unit"]] for e in done_units[-4:] if e["unit"] in units_by_id]
        lines += ["", "Settled by earlier units of this book (look at one of the same layout to record things the same way: keys, braces, dots, heading lines): "
                  + "; ".join(f"{u['id']} pdf {u['pages'][0]}-{u['pages'][-1]}" for u in recent if u.get("pages"))]
    d = h.get("done", {})
    lines += ["", "The unit is accepted only if, when you finish, `dig-a harness done` finds:"]
    if d.get("no_open_issues_without_decision", True):
        lines.append("- where the print does not show a digit or a word but other print settles it (a sum that closes one way, the same words "
                     "printed whole elsewhere on the page, a duty or share computed from a printed figure by a printed rate), restore it with a claim dig-a checks: `dig-a decide REF/rNNN/col --issue iNNN "
                     "--decision … --use VALUE --settled-by sum:TOTAL=PART+PART+… | same:CELL | same:CELL/SCALE@SOURCE | rate:CELL=BASE*RATE@SOURCE | "
                     "ratio:CELL=A÷B*SCALE@SOURCE` (docs/review.md). It is then no question "
                     "for a person. Two or more blotted cells of one sum: restore them together (`--with rNNN/col=VALUE` for each other "
                     "cell; dig-a accepts only when one reading of all their hidden digits closes); a cell already restored counts by its "
                     "value in the next claim. Leave for a person only what the evidence does not settle. Before a hidden or cut digit stays "
                     "a question for a person: search the book for the same figure printed elsewhere, at its own or another scale (`dig-a "
                     "find BOOK \"<visible digits>\"`, `--whole` once if pages are unsearched: a table in thousands is often printed whole in "
                     "units in a chapter), and compute any printed ratio the cell is part of (a yield, a figure per head, a share); restore it "
                     "with the scaled `same:CELL/SCALE@SOURCE` or `ratio:CELL=A÷B*SCALE@SOURCE`")
        lines.append("- no open issue on your pages without a suggestion (`dig-a decide`) explaining what to use, with reason codes "
                     "(`--why`, `--evidence`: `dig-a reasons`, docs/reasons.md);")
        lines.append("  a sum doubt carries what dig-a tried (`dig-a check` prints `tried:`; `dig-a trace`): look at the cell it names on the "
                     "print first, fix it or say why it is not the cause; never leave a sum doubt with no word on its difference (R50);")
        lines.append("  an explanation that rests on a footnote, a heading or another table cites it (`--cites fn:1`, `head:\"Tot. (1)\"`, `p49/t8b/r020/col`; "
                     "on `confirm`, `decide`, `note`, `flag`, `hold`); a footnote that explains a sum is `--outcome \"not an error\" --why false-alarm "
                     "--evidence footnote --cites fn:N`, not a misprint (R52);")
    if d.get("elements_named", True):
        lines.append("- every element on your pages named for a reader (`dig-a name REF --printed \"Table 57C · title\"` or `--ours \"…\"`, docs/names.md);")
    if d.get("coverage_no_unheld_lines", True):
        lines.append("- `dig-a coverage` showing no printed line unheld where it is printed on your pages (a line whose words are printed "
                     "elsewhere too is not held by that), or a `left_out` entry in method/ saying why;")
    lines.append("- the page's structure (R61): every element on your pages part of an item, a thing a reader names and would look up "
                 "or cite: a dictionary entry or article, a table (its two halves, its title and its footnotes are parts of the one "
                 "table), a section, a list; the running head and page number are an item of kind 'page'. Items sit in items "
                 "(`--parent`: small tables inside the article that holds them, articles inside a section) and go on over pages (one "
                 "item with every page it is on). Which items your pages hold is yours to decide from the print; the map may hold "
                 "some already (`dig-a map " + slug + "`): use those before making new ones. `dig-a map-add " + slug + " --kind KIND "
                 "--title \"…\" --pdf-pages N … [--parent mNNN] --basis \"…\"` once per item, then `dig-a part REF --of mNNN --as ROLE "
                 "[--continues-from PDF | --continues-on PDF]` for each element (ROLE: what it is in the item, e.g. text, table, "
                 "title, footnotes, continuation). Where the print names a block of a table's rows (one good with its countries and "
                 "total, one country's block), that block of its rows can be an item of its own inside the table's item: `dig-a part "
                 "REF --rows r001-r004 --of mNNN --as ROLE`, or one item per block beginning at each row of a given role: `dig-a part "
                 "REF --rows-from-roles ROLE --kind KIND [--parent mNNN] --dry-run` (then without --dry-run); optional, not asked at "
                 "hand-in. The viewer opens a page on its items and shows an item's parts when one is picked;")
    lines.append("- every table faithful to the print (docs/faithful.md): its printed column head recorded as header cells, each with its "
                 "words and units as printed over the columns it stands over (`dig-a structure REF --propose`, check, `--apply … --seen`; "
                 "the column ids are dig-a's and a reader never sees them, so never leave the head only in ids of your own or in the page's "
                 "head element); every line with no figure (a heading, a continent, a units line) given its row role (`dig-a role`); a "
                 "table printed with no column head says so (`dig-a header REF --none \"…\"`);")
    lines.append("- every printed reference on your pages with its target (R69): a footnote mark, 'See notes at end of table', "
                 "'(continued)', 'see Table 12', 'Eq. (3)', a key of units or symbols printed once for a section. Notes belong to the table "
                 "wherever they are printed (the end of the table, the foot of its last page, a notes page of the section): find them, "
                 "extract them, link them; say plainly when the book prints none. Extract the target, as an element on its own page, when "
                 "your pages cannot be read right without it (the notes of your figures, a key that defines your symbols, the header or "
                 "units a continuation shares, an equation your text uses); otherwise a link to its page is enough. Never extract more "
                 "than those small elements. `dig-a refs " + slug + " --unit " + unit["id"] + " --open` lists what has no target yet; "
                 "record what you see that dig-a does not find, and where each leads: `dig-a refs REF[/ROW[/COL]] --add --kind KIND "
                 "--printed \"…\" --to pN/ELEMENT | --place pN --why \"…\" | --external \"…\" | --none not-printed|not-a-mark|not-found "
                 "--looked \"…\" --why \"…\"` (a table's notes: `--kind note --to pN/footnotes`, for all its marks or `--mark M`). "
                 "Record the reference before you make its target on another page: that is what lets you work that element;")
    lines.append("- every non-empty cell of every element on your pages matched to where it is printed: a box on the page, or a reason "
                     "it has none. How you get there is yours: `dig-a pin REF` (a first pass from the OCR words), the boxes a reading "
                     "returned (`--from-reading`), the ink (`--fit`), `dig-a view REF --cells`, scripts of your own over the word boxes "
                     "and the scan; record what you worked out with `dig-a pin REF --from-file FILE` (a null box with \"why\" for a cell "
                     "you could not place). Then look at the boxes on the page and record that you did: `dig-a pin REF --reviewed \"…\"`. "
                     "The usual wrong match is the same words printed twice (the same country in the table beside, the same unit in "
                     "the next column, a text whose words are scattered over the page): `dig-a pin SLUG/pN --faults` (read-only) and hand-in list the "
                     "cells boxed outside their row or column, or far too small or too large for their text; move them, or confirm a "
                     "right one (\"confirmed\": \"why\"). "
                     "A rule you find for placing (e.g. figures set apart by space that are separate columns) is yours for these pages: "
                     "do not change dig-a for it; propose it in the report if you saw it hold on other pages too;")
    for c in d.get("checks", []):
        lines.append(f"- this command exiting 0: {c}")
    lines += ["- a report: what you did, errors in the first reading by kind and how found, what you did not verify, what you improved "
              "or tried (an entry in method/experiments.toml), counts of model calls, images and tool calls.",
              "- in the report, a line starting `harness:` saying what in this harness, its brief or its checks was wrong, missing or in the way "
              "(or `harness: nothing`). The next improvement step reads these.",
              "",
              f"Finish with: dig-a harness done {slug} {unit['id']} --report <file> --by <you>. If it refuses, fix what it says and run it again.",
              "Do not edit events.jsonl or readings by hand, do not change dig-a's code, do not commit."]
    return "\n".join(lines)


def already_held(slug, pages) -> list[str]:
    """Elements that already stand on a unit's pages: who made them, how far they were corrected, doubts open."""
    out = []
    for el in all_elements(slug):
        if el.ref.page not in pages or el.state()["kind"] != "table" or el.ref.element in ("head", "footnotes", "contents"):
            continue
        ev, st = el.events(), el.state()
        first = next((e for e in ev if e["event"] == "reading"), ev[0])
        last = ev[-1]
        out.append(f"pdf {el.ref.page} {el.ref.element}: {len(st['rows'])} rows, v{el.version()}, read by {first.get('by')}, "
                   f"last event {last['event']} by {last.get('by')} on {str(last.get('at'))[:10]}, {len(el.open_issues())} open doubts")
    return out


def pdf_pages_in(text) -> set[int]:
    """The pdf pages a text names: "pdf 362", "pdf 362, 363 and 366", "pdf 350-353", "p368"."""
    named = set()
    text = re.sub(r"\bp(\d+)\b", r"pdf \1", str(text))
    for run in re.findall(r"\bpdf\s+((?:\d+(?:\s*[-–]\s*\d+)?(?:\s*(?:,|and|&)\s*)?)+)", text):
        for a, b in re.findall(r"(\d+)(?:\s*[-–]\s*(\d+))?", run):
            named.update(range(int(a), int(b or a) + 1))
    return named


def _spans(pages) -> str:
    """[3, 4, 5, 9] -> '3-5, 9' (at most 8 runs, then '…')."""
    ps, out = sorted(set(pages)), []
    for p in ps:
        if out and p == out[-1][1] + 1:
            out[-1][1] = p
        else:
            out.append([p, p])
    s = ", ".join(f"{a}-{b}" if b > a else str(a) for a, b in out[:8])
    return s + (" …" if len(out) > 8 else "")


COST_RX = re.compile(r"\d[\d.,]*\s*(?:s|sec|secs|seconds?|min|minutes?|h|hours?|calls?|model calls?|requests?|tokens?|k tokens|images?)\b", re.I)


def plan_substance(slug, h, report: str | None) -> list[str]:
    """R57: what a plan must hold beyond existing (checked when a plan is handed in, never on plans accepted before):
    trial pages settled, numbers for every experiment, every pdf page in one unit or left out, anchors in every volume and
    part of the map, and the lessons the report adopted, tested and rejected."""
    import tomllib as _t
    problems, src = [], lib.source_dir(slug)
    exp = src / "method" / "experiments.toml"
    known = _t.loads(exp.read_text()) if exp.exists() else {}
    tried = [t for t in h.get("plan", {}).get("tried", []) if isinstance(known.get(t), dict)]
    plan_unit = next((u for u in h.get("unit", []) if u.get("kind") == "plan"), {})
    trial = set(plan_unit.get("pages") or [])
    for t in tried:                  # every experiment: pages, numbers, a cost
        e = known[t]
        pages = set(e.get("pages") or []) or pdf_pages_in(f"{e.get('test', '')} {e.get('result', '')}")
        trial |= pages
        miss = []
        if not pages:
            miss.append("no pages (pages = [N, …])")
        if not re.search(r"\d", str(e.get("result", ""))):
            miss.append("no numbers in result (errors by kind, or a measure)")
        if not (e.get("time") or e.get("calls") or e.get("model_calls") or COST_RX.search(f"{e.get('test', '')} {e.get('result', '')}")):
            miss.append('no cost (time = "…" or calls = N)')
        if miss:
            problems.append(f"experiment {t}: " + "; ".join(miss))
    for p in sorted(trial):          # the trial pages are settled as a unit would be
        els = [e for e in all_elements(slug, pages={p}) if not e.state().get("retired")]
        if not els:
            problems.append(f"trial page pdf {p} holds no element: settle it as a unit would")
            continue
        for el in els:
            if not el.state().get("base"):
                problems.append(f"{el.ref} has no reading as its base (dig-a adopt, or retire it)")
            for i in el.open_issues():
                if not i.get("decision"):
                    problems.append(f"open issue {i['id']} on {el.ref} has no suggestion (settle it or dig-a decide)")
    n = lib.source(slug).get("pdf_pages")
    if n:                            # every pdf page in exactly one unit, or recorded as left out
        units = [u for u in h.get("unit", []) if u.get("kind") != "plan"]
        owner: dict = {}
        for u in units:
            for p in u.get("pages") or []:
                owner.setdefault(p, []).append(u["id"])
        shared = set(h.get("plan", {}).get("shared", []) or [])
        left = left_out_pages(slug)
        none = [p for p in range(1, n + 1) if p not in owner and p not in left]
        twice = sorted(p for p, us in owner.items() if len(us) > 1 and p not in shared)
        outside = sorted(p for p in owner if p < 1 or p > n)
        if none:
            problems.append(f"pdf {_spans(none)} ({len(none)} pages) in no unit: give them to a unit, or `dig-a left-out {slug} PAGES --why …`")
        if twice:
            problems.append(f"pdf {_spans(twice)} in two units ({', '.join(owner[twice[0]])} …): one unit each, or [plan] shared = [pages split between units]")
        if outside:
            problems.append(f"pdf {_spans(outside)} named by units is outside the book ({n} pages)")
    anchors = {a.get("pdf_page") for a in lib.read_jsonl(src / "anchors.jsonl")}
    no_anchor = h.get("plan", {}).get("no_anchor", {}) or {}
    for m in lib.read_map(slug):     # an anchor in every volume and part the map names
        if m.get("kind") in ("volume", "part") and m.get("pdf_pages") and not anchors & set(m["pdf_pages"]) \
                and m.get("id") not in no_anchor and m.get("title") not in no_anchor:
            problems.append(f"map {m.get('id')} ({m['kind']} '{str(m.get('title'))[:40]}', pdf {m['pdf_pages'][0]}-{m['pdf_pages'][-1]}) has no anchor: "
                            f"`dig-a anchor {slug} --pdf-page N --printed P --seen …`, or [plan] no_anchor.{m.get('id')} = \"why\"")
    if report is not None:           # the lessons of other books: adopted, tested, rejected
        low = report.lower()
        if not ("lesson" in low and re.search(r"adopt", low) and re.search(r"test", low) and re.search(r"reject|not apply|n't apply|do not apply", low)):
            problems.append("the report does not say which lessons (`dig-a lessons`) were adopted, tested and rejected: one line each")
    return problems


def verify_plan(slug, h, fresh: bool = False, report: str | None = None):
    import tomllib as _t
    problems = []
    src = lib.source_dir(slug)
    if not lib.read_map(slug):
        problems.append("the map is empty: read the contents into it")
    units = [u for u in h.get("unit", []) if u.get("kind") != "plan"]
    if not units:
        problems.append("no units besides plan")
    problems += [f"unit {u['id']} has no pages" for u in units if not u.get("pages")]
    exp = src / "method" / "experiments.toml"
    known = _t.loads(exp.read_text()) if exp.exists() else {}
    tried = h.get("plan", {}).get("tried", [])
    if not tried:
        problems.append("[plan] tried is empty: try at least two ways of reading on real pages")
    problems += [f"[plan] tried names '{t}', which has no result in method/experiments.toml" for t in tried if not known.get(t, {}).get("result")]
    if not h.get("method", {}).get("summary"):
        problems.append("[method] summary is empty")
    b = h.get("method", {}).get("brief")
    if not b or not (src / b).is_file():
        problems.append(f"[method] brief '{b}' is not a file beside the source")
    if h.get("plan", {}).get("status") != "ready":
        problems.append('[plan] status is not "ready"')
    if fresh and not problems:      # R57: substance, only on a plan handed in now (accepted plans are not rechecked)
        problems += plan_substance(slug, h, report)
    return problems


def feedback(slug):
    """The `harness:` lines of reports since the last improvement step."""
    out = []
    for e in events(slug):
        if e["event"] == "improved":
            out = []
        elif e["event"] == "done":
            out += [f"{e['unit']}: {l.split(':', 1)[1].strip()}" for l in (e.get("report") or "").splitlines()
                    if l.lower().startswith("harness:") and l.split(":", 1)[1].strip().lower() not in ("", "nothing", "none")]
    return out


def fingerprint(slug, h):
    """What the harness and its brief were at an improvement step, so changes to them are seen."""
    src = lib.source_dir(slug)
    b = src / h.get("method", {}).get("brief", "")
    return {"harness": lib.sha256_file(path(slug))[:12], "brief": lib.sha256_file(b)[:12] if b.is_file() else None}


def pin_summary(slug, unit):
    """What `dig-a pin` says of a unit's tables: (lines to print, problems when the book requires pinning). Printed at `harness done`."""
    from . import pin as _pin
    lines, bad = [], []
    pages = set(unit["pages"])
    tot = {"figures": 0, "traced": 0}
    for e in all_elements(slug, pages=pages):
        if e.ref.element in ("head", "footnotes", "marks", "text", "contents"):
            continue
        st = e.state()
        if st["kind"] != "table" or not st["rows"] or st.get("retired") or re.match(r"raw|scratch|trial|tmp", e.ref.element, re.I):
            continue
        side = _pin.load(e, st)
        if side is None:
            bad.append(f"{e.ref} is not pinned (dig-a ocr {slug} {e.ref.page}; dig-a pin {e.ref})")
            continue
        if side["stale"]:
            bad.append(f"{e.ref} was pinned at v{side['version']} and has changed since (dig-a pin {e.ref})")
            continue
        c = side["counts"]
        tot["figures"] += c["figures"]
        tot["traced"] += c["boxed"]
        un = _pin.untraced(side)
        ucl = [l for l in side.get("unclaimed", {}).get("lines", []) if not l.get("weak")]
        lines.append(f"  {e.ref} v{side['version']}: {c['share']:.1%} of {c['figures']} figures traced" if c["share"] is not None else f"  {e.ref}: no figures")
        for u in un[:8]:
            lines.append(f"    untraced {u['row']}/{u['col']} ({u['status']}" + (f": OCR noise, no value read" if u["status"] == "ocr_noise" else f", page has {u['token']!r}" if u.get("token") else "") + ")")
        if len(un) > 8:
            lines.append(f"    … {len(un) - 8} more untraced (dig-a pin {e.ref} --list)")
        if ucl:
            lines.append(f"    {len(ucl)} printed lines with figures held by no cell (dig-a check {e.ref})")
    if tot["figures"]:
        lines.insert(0, f"pin: {tot['traced']} of {tot['figures']} figures of this unit are traced to a word on the page ({tot['traced'] / tot['figures']:.1%})")
    elif not lines and not bad:
        lines.append("pin: no table of this unit has been pinned")
    return lines, bad


# What `verify` asks of a unit at hand-in, and how units accepted before it was asked catch up: the refresh kinds that list what they
# lack (refresh.KINDS), or why none is needed. A requirement added without an entry here fails tests/test_requirements_refresh.py:
# whoever adds one (a step, an agent launched from chat, the coordinator) also says how old units get it.
CATCH_UP = {
    "no_open_issues_without_decision": "none: an accepted unit with a new open doubt is found by `harness recheck`, which runs verify again",
    "coverage_no_unheld_lines": ["held"],      # by place since 2026-11-16 (checklist 10): lines held only by words printed elsewhere
    "checks": "none: the book's own check scripts run again at `harness recheck`",
    "elements_named": ["names"],
    "structure": ["items"],              # always asked (R61), no [done] key: listed by name for the test
    "placement": ["placement", "pictures"],   # always asked (R65), no [done] key
    "faithful": ["structure", "roles"],       # always asked (R1, R68), no [done] key
    "pin": ["pins"],
    "refs": ["refs"],                    # always asked (R69), no [done] key
    "waits": ["waits"],                  # R110: listed at hand-in, never refused (doubts other print would settle, or that wait on it)
    "facts": ["facts"],                  # R114: nothing new at hand-in (the commands refuse a paragraph); accepted units' long decisions are listed
    "slips": ["slips"],                  # R115: check:slip doubts are open doubts at hand-in; accepted units list the runs not raised yet and readings replaced with no diagnosis
    # R111: no [done] key; asked when a typed table becomes a base (`import` refuses figures no reader read, a figure that differs from
    # every vision model reading gets a doubt check:typed that hand-in holds open). Accepted units: the `typed` kind lists the figures
    # typed before, where the model read another and nothing says what is printed
    "typed_figures": ["typed"],
}


from .items import SCRATCH as I_SCRATCH, working as I_working  # noqa: E402  (one filter for working elements at hand-in and in the refresh list)


def placement_problems(el) -> list[str]:
    """What hand-in refuses of one element's placement (R65): cells with neither box nor reason, boxes off the page, pictures off their
    ink or with no box, suspect boxes, no character size, boxes nobody looked at. [] for an element with no rows, retired or working."""
    from . import pin as P
    if not el.state()["rows"] or el.state().get("retired") or I_working(el):
        return []
    problems = []
    pl = P.placement(el)
    if pl["missing"]:
        problems.append(f"{el.ref}: {len(pl['missing'])} cells with neither a box nor a reason ({', '.join(pl['missing'][:6])}"
                        f"{'…' if len(pl['missing']) > 6 else ''}): box them any way you like and record them "
                        f"(dig-a pin {el.ref} --from-file FILE, or REF/ROW/COL --box), or say why not (a null box with \"why\")")
    if pl["off_page"]:
        problems.append(f"{el.ref}: boxes off the page: {', '.join(pl['off_page'][:4])}")
    if pl.get("pictures_off"):
        problems.append(f"{el.ref}: picture boxes that do not fit their ink: {'; '.join(pl['pictures_off'][:3])}")
    if pl["pictures_missing"]:
        problems.append(f"{el.ref}: pictures printed in the text (▣) with no box of their own: {', '.join(pl['pictures_missing'][:4])} "
                        f"(\"figures\": [[…], …] per cell in a --from-file entry, in order)")
    if pl["suspect"]:
        problems.append(f"{el.ref}: {len(pl['suspect'])} suspect boxes ({'; '.join(pl['suspect'][:3])}): fix them, "
                        f"or confirm a right one (\"confirmed\": \"why\" in a --from-file entry)")
    if not pl["measured"]:
        problems.append(f"{el.ref}: the page's character size is unknown (no OCR words), so box sizes are not checked: "
                        f"dig-a ocr {el.ref.slug} {el.ref.page}")
    if not pl["missing"] and not pl["reviewed"]:
        problems.append(f"{el.ref}: nobody looked at its boxes since they last changed: dig-a view {el.ref} --cells, then "
                        f"dig-a pin {el.ref} --reviewed \"what you looked at, what you found\"")
    return problems


def made_since(slug, unit, at: str) -> list:
    """The elements on the unit's pages made at or after `at` (a refresh's claim): new work, whoever's unit it is."""
    if not at:
        return []
    out = []
    for el in all_elements(slug, pages=set(unit.get("pages") or [])):
        evs = el.events()
        if evs and str(evs[0].get("at") or "") >= at and not el.state().get("retired"):
            out.append(el)
    return out


def new_work_problems(slug, unit, at: str) -> list[str]:
    """R78: what a refresh made is new work and is held to today's hand-in, whatever the unit was accepted under: every element made
    since the refresh was claimed (the page's text from a blocks reading, a table a reading made) is part of an item and placed, its
    boxes looked at. Units accepted before a requirement are not failed for their old elements (the refresh list carries those)."""
    from . import items as I
    els = made_since(slug, unit, at)
    return I.problems(els) + [p for el in els for p in placement_problems(el)]


def _clear_claim(el, i: dict, rels: list | None):
    """A doubt on a clear cell (no ?) whose value to use, what the cell prints, a sum of its own table proves, counting the cells
    restored from evidence: (the value to use: the doubt's own, else what the cell prints; the sum: claims that prove it; the table's
    relations, found once for the next doubt). A sum doubt (check:sum) is tried on the relation it doubts only (its total and lines as
    the doubt records them): another sum through the cell that closes says nothing of that one; any other doubt on the table's
    relations (settles.sum_claims: none when one the cell is surely in does not close). None for a held or blank cell, a doubt not on
    one cell, a sum doubt that records no lines (also one an agent raised, why sum-off), or another doubt with no value to use. A value to use other than the print fits no
    claim: nothing is proved."""
    from . import settles
    st = el.state()
    r, c = i.get("row"), i.get("col")
    printed = str((st["rows"].get(r) or {}).get(c) or "") if r and c else ""
    if not printed.strip() or "?" in printed:
        return None
    if i.get("use") is None and i.get("found_by") != "check:sum":
        return None                     # a doubt that says no value to use asks something a sum does not answer
    if "sum-off" in (i.get("why") or []) and i.get("found_by") != "check:sum":
        return None                     # a sum that does not close, its lines not recorded: another sum through the cell that closes
                                        # (the total = foreign + colonies, tabgencom p175) says nothing of the one doubted
    use = str(i["use"]) if i.get("use") is not None else printed
    if i.get("found_by") == "check:sum":
        d = i.get("detail") or {}
        if d.get("members") and d.get("axis") == "rows":
            own = [{"axis": "rows", "total": r, "members": d["members"], "at": c, "member_col": d.get("member_col") or c}]
        elif d.get("members") and d.get("axis") == "columns":
            own = [{"axis": "columns", "total": c, "members": d["members"]}]
        else:
            return None
        return use, settles.sum_claims(el, st, r, c, use, own), rels
    from . import numfmt
    if numfmt.value(printed, numfmt.of(el.ref.slug)) is None:
        return None                     # not a figure (a name, a label): in no sum, and the table's sums are not looked for
    if rels is None:
        rels = settles.relations(el, st)
    return use, settles.sum_claims(el, st, r, c, use, rels), rels


def verify(slug, unit, h, fresh: bool = False, report: str | None = None):
    """What stops a unit from being accepted; empty when it may be. `fresh`: the unit is being finished now (`harness done`), not
    rechecked: requirements added later (R46 names) bind new work and are backfilled for old units, not failed on them."""
    if unit.get("kind") == "plan":
        return verify_plan(slug, h, fresh=fresh, report=report)
    problems = []
    d = h.get("done", {})
    pages = set(unit["pages"])
    els = all_elements(slug, pages=pages)
    if refs_bound(slug, unit, fresh):   # R69: elements this unit made outside its pages for its references are held to its checks
        from . import printrefs
        outside = printrefs.outside_elements(slug, pages)
        claimed = [e["at"] for e in events(slug) if e.get("unit") == unit.get("id") and e["event"] == "claimed"]
        if claimed:           # only those it made while it held the unit: an element another unit made is that unit's to answer for
            outside = [el for el in outside if (el.events() or [{}])[0].get("at", "") >= claimed[-1]]
    else:
        outside = []
    if unit.get("tables", True) and not any(e.state()["kind"] == "table" and e.ref.element not in ("head", "footnotes") for e in els):
        problems.append("no table element on these pages (a unit of pages with no table — blank, title, text — says `tables = false` "
                        "in harness.toml; never make up a table to pass)")
    from . import blank as _Bl
    blank_pages = {p for p in pages if _Bl.said(slug, p) is not None}
    for p in sorted(pages):            # every page of the unit holds something (a page of notes only holds its footnotes)
        if not any(e.ref.page == p for e in els):
            if p in blank_pages:       # said to print nothing, and checked against the page again now
                why = _Bl.why_not(slug, p)
                if why:
                    problems.append(f"pdf {p} holds no element, and its blank statement no longer holds: {why}")
                continue
            problems.append(f"pdf {p} holds no element (a page that prints nothing: dig-a blank {slug}/p{p} --seen \"what the page shows\"; "
                            "never make up a part to fill it)")
    if d.get("no_open_issues_without_decision", True):
        for el in els + outside:
            rels = None                        # the sum relations of this element's own table, found once (settles.sum_claims)
            for i in el.open_issues():
                if not i.get("decision"):
                    off = _clear_claim(el, i, rels) if i.get("found_by") == "check:sum" else None
                    problems.append(f"open issue {i['id']} on {el.ref} ({i['found_by']}) has no suggestion: settle it or `dig-a decide` it"
                                    + (f" (the sum it doubts closes as printed, counting the cells restored from evidence: a false "
                                       f"alarm, settled by evidence: dig-a decide {el.ref}/{i['row']}/{i['col']} --issue {i['id']} "
                                       f"--decision \"…\" --use {off[0]} " + " ".join(f"--settled-by {c}" for c in off[1]) + ")"
                                       if off and off[1] else ""))
                elif i.get("settles") and i.get("row") and i.get("col") and i.get("use") is not None:      # R82: a claim is checked again here
                    from . import settles
                    st_i = el.state()
                    if not all(settles.holds(el, st_i, i["row"], i["col"], str(i["use"]), s) for s in i["settles"]):
                        problems.append(f"open issue {i['id']} on {el.ref}: the evidence it was settled by no longer holds against the cells "
                                        f"as they are now (a cell of the claim changed or is doubted): decide it again, or leave it for a person")
                elif (i.get("row") and i.get("col") and i.get("use") is not None
                      and "?" in str((el.state()["rows"].get(i["row"]) or {}).get(i["col"]) or "")):
                    from . import settles              # a held cell whose suggestion a printed rate proves: settled by evidence, not asked
                    claim = settles.rate_claim(el, el.state(), i["row"], i["col"], str(i["use"]))
                    if claim:
                        problems.append(f"open issue {i['id']} on {el.ref}: its value to use {i['use']} is proved by the rate printed on its "
                                        f"line, so it is settled by evidence, not left for a person: dig-a decide {el.ref}/{i['row']}/{i['col']} "
                                        f"--issue {i['id']} --decision \"…\" --use {i['use']} --settled-by {claim}")
                        continue
                    if rels is None:
                        rels = settles.relations(el, el.state())
                    sums = settles.sum_claims(el, el.state(), i["row"], i["col"], str(i["use"]), rels)
                    if sums:                           # the same for a sum of its own table that closes only with that value
                        problems.append(f"open issue {i['id']} on {el.ref}: its value to use {i['use']} is the only one with which a sum of "
                                        f"its table closes, so it is settled by evidence, not left for a person: dig-a decide "
                                        f"{el.ref}/{i['row']}/{i['col']} --issue {i['id']} --decision \"…\" --use {i['use']} "
                                        + " ".join(f"--settled-by {c}" for c in sums))
                elif i.get("row") and i.get("col") and (off := _clear_claim(el, i, rels)):
                    rels = off[2]                      # a doubt on a clear cell whose printed value a sum closes on, restored cells counted
                    if off[1]:
                        problems.append(f"open issue {i['id']} on {el.ref}: "
                                        + ("the sum it doubts closes as printed, counting the cells restored from evidence, so it is a false "
                                           "alarm" if i.get("found_by") == "check:sum" else
                                           f"its value to use {off[0]} is what the cell prints, and a sum of its table closes with it")
                                        + f", settled by evidence, not left for a person: dig-a decide {el.ref}/{i['row']}/{i['col']} "
                                        f"--issue {i['id']} --decision \"…\" --use {off[0]} " + " ".join(f"--settled-by {c}" for c in off[1]))
    if fresh and d.get("elements_named", True):       # R46: every element on the unit's pages has a name a reader understands
        for el in els + outside:
            if not el.state().get("name"):
                problems.append(f"{el.ref} has no name: dig-a name {el.ref} --printed \"Table 57C · title as printed\" or --ours \"…\" (docs/names.md)")
    if d.get("coverage_no_unheld_lines", True):
        from . import coverage
        named = left_out_pages(slug)
        for p in sorted(pages):
            if p in named:                     # waived only where a left_out entry names this page
                continue
            if p in blank_pages and _Bl.holds(slug, p):     # prints nothing: the OCR's specks there are no lines to hold
                continue
            unheld, done = coverage.answered(slug, coverage.page(slug, p, run_ocr=True))     # a line an agent answered stands answered
            said = ""
            if done:
                who = sorted({str(a.get("by")) for _, a in done})
                said = f"{len(done)} line{'s' if len(done) > 1 else ''} answered by {', '.join(who)} (dig-a looked {slug}/p{p})"
                print(f"  pdf {p}: printed lines no part holds: {said}", flush=True)
                for u, a in done:           # a claim no tool can check, shown by its text for the reviewer
                    if a.get("not_print"):
                        print(f"    not print, says {a.get('by')}: y≈{u['y']}‰ '{u['text'][:100]}' — {a['not_print']}", flush=True)
            if unheld:
                problems.append(f"pdf {p}: {len(unheld)} printed lines no part holds where they are printed, e.g. y≈{unheld[0]['y']}‰ "
                                f"'{unheld[0]['text'][:60]}' (dig-a coverage {slug}/p{p}; each is answerable: dig-a looked {slug}/p{p} "
                                f"--item {unheld[0]['key']} --held-by PART/ROW … or --not-print …)" + (f"; {said}" if said else "")
                                + (f"; {again} answered before without naming what holds it, or by units that no longer spell it: asked again"
                                   if (again := sum(1 for u in unheld if u.get("asked_again"))) else ""))
    if faithful_bound(slug, unit, fresh):      # the print's own structure, not dig-a's column ids (docs/faithful.md)
        from . import refresh as _R
        problems += _R.faithful_items(slug, pages)
    if fresh and d.get("placed") is False:
        problems.append(PLACED_GONE + ".")
    if placement_bound(slug, unit, fresh):   # placement as the unit's outcome, in every book: however the agent did it, every
        for el in els + outside:            # non-empty cell is boxed on the page or said why not, and the agent looked at the boxes
            problems += placement_problems(el)
    if fresh and d.get("items") is False:
        problems.append(ITEMS_GONE + ".")
    if structure_bound(slug, unit, fresh):    # R61: every element on the unit's pages is part of an item (an entry, article, table,
        from . import items as I            # or page furniture); units accepted before the check are not held to it
        problems += I.problems(els + outside)
    if refs_bound(slug, unit, fresh):         # R69: every printed reference on the unit's pages has a target, wherever in the book
        from . import printrefs
        problems += printrefs.problems(els)
    if d.get("pin"):      # the book asks for it (harness.toml [done] pin = true): every table pinned at its current version
        problems += [f"pin required: {m}" for m in pin_summary(slug, unit)[1]]
    for c in d.get("checks", []):
        names = sorted({e.ref.element for e in els})
        cmd = c.format(slug=slug, first=min(pages), last=max(pages), name=unit.get("name", unit["id"]),
                       pages=" ".join(map(str, sorted(pages))), elements=" ".join(names),
                       refs=" ".join(str(e.ref) for e in els if e.ref.element not in ("head", "footnotes", "text", "contents")))
        done = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=lib.home().parent)
        if done.returncode:
            problems.append(f"check failed: {cmd}: {(done.stdout + done.stderr).strip()[-200:]}")
    return problems


# ---- the project harness: the tool itself improves from what every book's agents report ----------------

PROJECT_EVERY = 6        # book improvement steps (all books together) between project steps


def project_log():
    return lib.home() / "project-log.jsonl"


def project_events():
    return lib.read_jsonl(project_log())


def books():
    return sorted(d.parent.name for d in (lib.home() / "sources").glob("*/harness.toml"))


def project_fingerprint():
    """What dig-a itself is: its code and its docs. A project step must change it when there is feedback."""
    import hashlib
    root = Path(__file__).resolve().parents[2]
    h = hashlib.sha256()
    for f in sorted([*root.glob("src/diga/*.py"), *root.glob("docs/*.md"), root / "AGENTS.md", *root.glob("tests/*.py")]):
        h.update(f.name.encode() + f.read_bytes())
    return h.hexdigest()[:12]


def counted_improvements(slug):
    """The `improved` events that count as a step: one with no unit done since the previous counted one is a duplicate
    (the same step recorded again) and is collapsed into it."""
    out, fresh = [], True       # the first step needs no unit before it
    for e in events(slug):
        if e["event"] == "done":
            fresh = True
        elif e["event"] == "improved":
            if fresh:
                out.append(e)
            fresh = False
    return out


def project_since():
    """Book improvement steps since the last project step, and the `harness:` lines they carried."""
    last = max((e["at"] for e in project_events() if e["event"] == "project_improved"), default="")
    steps, lines = 0, []
    for slug in books():
        for e in counted_improvements(slug):
            if e.get("at", "") > last:
                steps += 1
                lines += [f"{slug} {l}" for l in (e.get("feedback") or [])]
    return steps, lines


def project_gate():
    steps, lines = project_since()
    if steps >= PROJECT_EVERY:
        return (f"{steps} book improvement steps since the last project step: the tool itself is due for one. "
                f"`dig-a project feedback` lists what {len(lines)} reports said; change dig-a (src/, docs/, tests/) for what recurs, "
                f"then `dig-a project improve --what \"…\" --result \"…\"` (runs the tests and rechecks every book).")
    return None


# ---- complaints: every `harness:` line is filed, counted, and closed by a fix or a reason --------------------
# Before this, an improvement step saw only the lines since the previous step, so a complaint not fixed in its
# wave was forgotten and came back as "new" (Indisch: "tl_flags is useless" in 13 reports, never acted on).

COMPLAINT_LIMIT = 3          # a complaint reported this often must be fixed or rejected before the next wave


def complaints_path(slug):
    return lib.source_dir(slug) / "complaints.jsonl"


def harness_lines(slug):
    """Every `harness:` line of every accepted report: [(unit, text)]."""
    out = []
    for e in events(slug):
        if e["event"] == "done":
            for l in (e.get("report") or "").splitlines():
                if l.lower().startswith("harness:"):
                    t = l.split(":", 1)[1].strip()
                    if t.lower().strip(". ") not in ("", "nothing", "none", "nothing in the way"):
                        out.append((e["unit"], t))
    return out


def complaints(slug):
    """{id: {text, units, status, how, scope}} from the complaints log."""
    out = {}
    for e in lib.read_jsonl(complaints_path(slug)):
        if e["event"] in ("nothing", "reach"):    # a report filed as needing no complaint, a comment's reach (R44): not complaints
            continue
        c = out.setdefault(e["id"], {"id": e["id"], "text": "", "units": [], "status": "open", "how": None, "scope": "book"})
        if e["event"] == "new":
            c.update(text=e["text"], scope=e.get("scope", "book"), recurs=list(e.get("recurs") or []))
            c["units"].append(e["unit"])
        elif e["event"] == "seen":
            c["units"].append(e["unit"])
            c["status"] = "open" if c["status"] in ("open", "fixed?") else c["status"]
        elif e["event"] in ("fixed", "rejected"):
            # who closed it and in which run (the run id since R63, else read from an agent's name 'claude subagent (…, run RID)')
            rid = e.get("run") or (re.search(r"\brun (\S+?)\)", e.get("by") or "") or [None, None])[1]
            c.update(status=e["event"], how=e.get("how"), closed_at=e.get("at"), closed_by=e.get("by"), closed_run=rid)
        elif e["event"] == "reopened":
            c.update(status="open", how=None)
        elif e["event"] == "awaiting_refresh":       # the tool fix exists; the legacy pages still need a refresh to take it
            c.update(status=AWAITING, how=e.get("how"), awaiting_at=e.get("at"))
        elif e["event"] == "scope":
            c["scope"] = e["scope"]
        elif e["event"] == "claim":         # R57: a claim about dig-a checked against its code and docs
            c.update(claim=e["claim"], claim_how=e.get("how"), claim_by=e.get("by"))
    for c in out.values():
        if not c.get("claim") and is_claim(c):
            c["claim"] = "unverified"
    return out


CLAIM_RX = re.compile(r"\b(?:cannot|can ?not|can't|unable to|no way to|lacks?|is missing|are missing|not (?:possible|supported|available|in (?:this checkout|dig-a))|"
                      r"has no|have no|does not (?:support|have|allow|handle|let|keep|record|box|read|work)|doesn't|no support|nothing (?:holds|records|keeps))\b", re.I)


def is_claim(c: dict) -> bool:
    """A complaint scoped to dig-a that says dig-a lacks something or cannot do something: a claim to check, not a fact (R57)."""
    return c.get("scope") == "folio" and bool(CLAIM_RX.search(c.get("text") or ""))


def claim_mark(c: dict) -> str:
    """How a claim about dig-a is shown: '' (no claim, or verified), '[UNVERIFIED claim about dig-a] ', '[REFUTED in part: …] '."""
    k = c.get("claim")
    if k == "unverified":
        return "[UNVERIFIED claim about dig-a] "
    if k in ("refuted", "refuted in part"):
        return f"[{k.upper()}: {(c.get('claim_how') or '')[:160]}] "
    return ""


_STOP = set("the a an of to in on and or is was its it by for at as be with".split())


def _pairs(t: str) -> set:
    """Pairs of words next to each other (ids and numbers left out): 'no box', 'close up', 'up look'."""
    w = [x for x in re.findall(r"[a-z0-9à-ÿ]+", (t or "").lower()) if x not in _STOP and not re.fullmatch(r"[a-z]?\d+", x)]
    return set(zip(w, w[1:]))


def recurs_of(text: str, how: str | None = None) -> list[dict]:
    """Complaints already marked fixed, in every book, whose cause reads like this one (two pairs of words or more in common, e.g. 'no box'
    and 'close up'; single words matched half the ledger): a cause that comes back after its fix (c009, Indisch p322: figures with no
    box of their own, fixed in French c118/c121). [{slug, id, text, how, shared}], most alike first."""
    mine = _pairs(f"{text} {how or ''}")
    out = []
    for slug in sorted(d.parent.name for d in (lib.home() / "sources").glob("*/complaints.jsonl")):
        for c in complaints(slug).values():
            if c["status"] != "fixed":
                continue
            sh = mine & _pairs(f"{c['text']} {c.get('how') or ''}")
            if len(sh) >= 2:
                out.append({"slug": slug, "id": c["id"], "text": c["text"], "how": c.get("how"), "shared": len(sh)})
    return sorted(out, key=lambda x: -x["shared"])


def unfiled(slug):
    """Units whose harness lines are not yet filed as complaints."""
    filed = {e["unit"] for e in lib.read_jsonl(complaints_path(slug)) if e["event"] in ("new", "seen", "nothing")}
    return sorted({u for u, _ in harness_lines(slug)} - filed)


def complaint_gate(slug):
    """Why an improvement step cannot be recorded yet, or None."""
    problems = []
    uf = unfiled(slug)
    if uf:
        problems.append(f"{len(uf)} reports' harness lines are not filed: `dig-a complaints {slug} --unfiled` lists them; "
                        f"file each with `dig-a complaints {slug} --file UNIT --text \"…\"` (new) or `--file UNIT --same cNNN` (seen again)")
    for c in complaints(slug).values():
        if c["status"] == "open" and len(c["units"]) >= COMPLAINT_LIMIT and c["scope"] == "book":
            problems.append(f"{c['id']} reported {len(c['units'])} times and still open: {c['text'][:120]} — fix it "
                            f"(`--fixed {c['id']} --how \"…\"`), reject it with a reason (`--rejected {c['id']} --how \"…\"`), "
                            f"or if it needs dig-a itself, `--scope {c['id']} dig-a`")
    return problems


# ---- reviewer comments feed improvement (R34) ------------------------------------------------------------------------
# A comment that found a real error on a page means the checks missed it: its answer records a cause, a complaint filed with the
# comment's id ("comment c003: …"), or "no error" said plainly. Counted per book (`harness status`) and across books (`project feedback`).

AWAITING = "awaiting refresh"     # 'fix ready, awaiting refresh': still open, closed when a refresh has run on the comment's pages


def is_open(c: dict) -> bool:
    """Open, or fixed in dig-a and waiting for the refresh of the legacy pages it was found on."""
    return c.get("status") in ("open", AWAITING)


def awaiting_refresh(slug: str, cid: str) -> dict:
    """Where a complaint 'fix ready, awaiting refresh' stands: {pages, units: [{unit, refreshed}] holding its comment's pages, closes_on}.
    It is closed (`harness done --refresh`) when every unit holding those pages has been refreshed after the fix."""
    from . import viewer
    cs = complaints(slug)
    c = cs.get(cid) or {}
    cms = {x["id"]: x for x in viewer.comments(slug)}
    pages = sorted({cms[k].get("page") for k, v in comment_complaints(slug).items() if cid in v and k in cms and cms[k].get("page") is not None})
    _, st, _ = state(slug)
    refreshed = {}
    for e in events(slug):
        if e.get("event") == "refreshed":
            refreshed[e["unit"]] = e["at"]
    units = [{"unit": uid, "refreshed": bool(refreshed.get(uid) and refreshed[uid] > (c.get("awaiting_at") or ""))}
             for uid, u in st.items() if u["state"] == "done" and set(u["unit"].get("pages") or []) & set(pages)]
    return {"pages": pages, "units": units, "closes_on": all(x["refreshed"] for x in units) if units else False}


def close_refreshed(slug: str, unit: str, by=None) -> list[str]:
    """After a unit's refresh: close the complaints 'awaiting refresh' whose comment pages are now all refreshed."""
    closed = []
    for c in complaints(slug).values():
        if c["status"] != AWAITING:
            continue
        w = awaiting_refresh(slug, c["id"])
        if any(x["unit"] == unit for x in w["units"]) and w["closes_on"]:
            lib.append_jsonl(complaints_path(slug), lambda ex, cid=c["id"]: {"event": "fixed", "id": cid, "at": lib.now(), "by": lib.who(by),
                                                                           "how": f"{c.get('how') or 'fixed in dig-a'}; refreshed in {', '.join(x['unit'] for x in w['units'])}"})
            closed.append(c["id"])
    return closed


_REFRESH_CACHE: dict = {}


def refresh_units_for(lesson_id: str, slugs=None) -> dict:
    """{slug: [(unit, n items, kinds)]}: accepted units whose refresh list carries this lesson (a comment 'SLUG/cNNN'), oldest first."""
    from . import refresh as R
    out = {}
    for b in slugs or books():
        if b not in _REFRESH_CACHE:
            try:
                _REFRESH_CACHE[b] = R.book(b)
            except Exception:          # noqa: BLE001  (a book whose list cannot be built names no units)
                _REFRESH_CACHE[b] = []
        us = [(c["unit"], len(c["items"]), sorted({it["kind"] for it in c["items"] if any(L["id"] == lesson_id for L in it.get("lessons") or [])}))
              for c in _REFRESH_CACHE[b] if any(L["id"] == lesson_id for it in c["items"] for L in it.get("lessons") or [])]
        if us:
            out[b] = us
    return out


def refresh_fix_line(slug: str, cid: str, comment: str | None, slugs=None) -> str:
    """'fix: refresh units …' for a complaint awaiting refresh: the units on its own pages first (they close it), then how many units in each
    book carry the same lesson."""
    w = awaiting_refresh(slug, cid)
    own = [x["unit"] for x in w["units"] if not x["refreshed"]]
    per = refresh_units_for(f"{slug}/{comment}", slugs) if comment else {}
    s = f"fix ready, awaiting refresh: refresh {', '.join(own) or '(its pages are refreshed)'} in {slug} (p{', p'.join(map(str, w['pages']))}) to close {cid}"
    if per:
        s += "; the same lesson in " + ", ".join(f"{b} {len(v)} units ({', '.join(u for u, _, _ in v[:3])}{' …' if len(v) > 3 else ''})"
                                                 for b, v in sorted(per.items(), key=lambda kv: -len(kv[1])))
    return s + f" (dig-a harness refresh {slug} UNIT --by NAME)"


def comment_complaints(slug) -> dict:
    """{comment id: [complaint ids]} for complaints whose text names the comment ('comment c003', 'comments c003, c004')."""
    out: dict = {}
    for c in complaints(slug).values():
        m = re.match(r"\s*comments?\s+((?:c\d{3,}[\s,;&and]*)+)", c["text"] or "", re.I)
        for cid in re.findall(r"c\d{3,}", m.group(1)) if m else []:
            out.setdefault(cid, []).append(c["id"])
    return out


def comment_cause(slug, cid) -> dict | None:
    """The recorded cause of a comment, or None: {"complaint": [ids]} when complaints name it, else the 'no error' its answer said."""
    from . import viewer
    named = comment_complaints(slug).get(cid)
    if named:
        return {"complaint": named}
    c = next((x for x in viewer.comments(slug) if x["id"] == cid), None)
    if (c or {}).get("cause"):
        return c["cause"]
    for x in reversed((c or {}).get("answers") or []):
        if x.get("cause"):
            return x["cause"]
    return None


def uncaused_comments(slug) -> list[dict]:
    """Comments answered or closed with no cause recorded (answered before R34's rule, or by hand): `dig-a comments --uncaused` lists them
    so each can be given one (`--cause-of cNNN --cause cMMM` or `--no-error "why"`)."""
    from . import viewer
    named = comment_complaints(slug)
    out = []
    for c in viewer.comments(slug):
        if c["id"] in named or c.get("cause") or any(x.get("cause") for x in c["answers"]):
            continue
        if c["open"] and not c["answers"]:
            continue
        out.append(c)
    return out


def comment_counts(slug) -> dict:
    """Comments of a book by outcome: caught (a real error a reviewer found, with its complaint), no_error, open, uncaused
    (answered or closed with no cause recorded: before R34, or by hand)."""
    from . import viewer
    cs = viewer.comments(slug)
    named = comment_complaints(slug)
    n = {"comments": len(cs), "open": 0, "caught": 0, "no_error": 0, "uncaused": 0, "complaints": sorted({k for v in named.values() for k in v})}
    for c in cs:
        cause = {"complaint": named[c["id"]]} if c["id"] in named else (c.get("cause") or next((x["cause"] for x in reversed(c["answers"]) if x.get("cause")), None))
        if cause and cause.get("complaint"):
            n["caught"] += 1
        elif cause and cause.get("no_error"):
            n["no_error"] += 1
        elif c["open"] and not c["answers"]:
            n["open"] += 1
        else:
            n["uncaused"] += 1
    return n


# ---- a comment's reach (R44): cell, table, book or project ---------------------------------------------------------------------------
# A reviewer's comment on one table often points at something general (Indisch c006: older tables store year lines as a first-column
# value; that holds in every book whose early units predate the printed structure). The reach is kept in the book's complaints ledger
# ({"event": "reach", "comment": cNNN, "reach": …}); with none recorded, a cause filed as a diga-scoped complaint has project reach.

REACHES = ("cell", "table", "book", "project")
LEGACY_RX = re.compile(r"legacy|older|old (?:unit|table|page)s?|before (?:the|layout|word|pin|structure)|predate|new system|run before|"
                       r"not faithful|faithful|first[- ]column value|year lines?", re.I)


def record_reach(slug, cid, reach, by=None, default=False, elsewhere: int | None = None):
    """`elsewhere`: on how many other pages of the book the same holds (a book reach), as the answering agent counted them."""
    if reach not in REACHES:
        raise lib.FolioError(f"--reach: one of {', '.join(REACHES)}")
    if elsewhere is not None and (not isinstance(elsewhere, int) or elsewhere < 0):
        raise lib.FolioError("--elsewhere: a count of pages, 0 or more")
    return lib.append_jsonl(complaints_path(slug), lambda ex: {"event": "reach", "comment": cid, "reach": reach, "at": lib.now(), "by": lib.who(by),
                                                               **({"default": True} if default else {}),
                                                               **({"elsewhere": elsewhere} if elsewhere is not None else {})})


def comment_reach(slug, cid, cause=None) -> dict:
    """{"reach": cell|table|book|project|None, "how": "recorded"|"inferred …"|None, "elsewhere": other pages of the book or None}."""
    rec = [e for e in lib.read_jsonl(complaints_path(slug)) if e.get("event") == "reach" and e.get("comment") == cid]
    if rec:
        n = next((e["elsewhere"] for e in reversed(rec) if e.get("elsewhere") is not None and e["reach"] == rec[-1]["reach"]), None)
        return {"reach": rec[-1]["reach"], "how": "taken as cell (none given)" if rec[-1].get("default") else "recorded",
                **({"elsewhere": n} if n is not None else {})}
    cause = cause if cause is not None else comment_cause(slug, cid)
    cs = complaints(slug)
    folio = [x for x in (cause or {}).get("complaint") or [] if cs.get(x, {}).get("scope") == "folio"]
    if folio:
        return {"reach": "project", "how": f"inferred: complaint {', '.join(folio)} is scoped to dig-a"}
    return {"reach": None, "how": None}


def project_reach_causes() -> list[dict]:
    """Every comment, in every book, whose cause has project reach: {slug, comment, page, text, complaints [(id, status, text)], open,
    legacy (the comment is about work done before today's tools: a gap to backfill), how}."""
    from . import viewer
    out = []
    for slug in books():
        try:
            cms = viewer.comments(slug)
        except Exception:          # noqa: BLE001
            continue
        cs = complaints(slug)
        for c in cms:
            cause = comment_cause(slug, c["id"])
            r = comment_reach(slug, c["id"], cause)
            if r["reach"] != "project":
                continue
            comp = [(x, cs[x]["status"], cs[x]["text"]) for x in (cause or {}).get("complaint") or [] if x in cs]
            text = " ".join(str(c.get("text") or "").split())
            out.append({"slug": slug, "comment": c["id"], "page": c.get("page"), "text": text, "complaints": comp, "how": r["how"],
                        "open": any(st in ("open", AWAITING) for _, st, _t in comp) or (not comp and c.get("open")),
                        "awaiting": [x for x, st, _t in comp if st == AWAITING],
                        "legacy": bool(LEGACY_RX.search(text + " " + " ".join(t for _, _, t in comp)))})
    return out


def gap_kinds(text: str) -> list[str]:
    """Which legacy gaps a project-reach comment is about: printed structure, pins (boxes), or both."""
    k = []
    if re.search(r"structure|header|faithful|year line|first[- ]column|role|span", text, re.I):
        k.append("no_structure")
    if re.search(r"box|pin|ocr|layout|cell", text, re.I):
        k.append("not_pinned")
    return k or ["no_structure", "not_pinned"]


def reach_pointers(slug) -> list[str]:
    """`harness next` in every book: one line per project-reach comment cause still open or still leaving legacy gaps, with this book's
    count of the same gap, so the book steps backfill them (R44)."""
    items = [x for x in project_reach_causes() if x["open"] or x["legacy"]]
    if not items:
        return []
    from . import progress as P
    try:
        gaps = P.legacy_gaps(slug)
    except Exception:          # noqa: BLE001
        gaps = {}
    out = []
    for x in items[:5]:
        here = "; ".join(f"{P.GAP_NAMES[k]} here: {gaps[k]}" for k in gap_kinds(x["text"] + " " + " ".join(t for _, _, t in x["complaints"]))
                         if gaps.get(k) is not None)
        if x.get("awaiting"):          # the fix is in dig-a: what is left is refreshing the legacy units, here first
            us = refresh_units_for(f"{x['slug']}/{x['comment']}", [slug]).get(slug, [])
            out.append(f"PROJECT REACH: {x['slug']} comment {x['comment']} (p{x['page']}): fix ready, awaiting refresh. "
                       + (f"fix: refresh units {', '.join(f'{u} ({n} items)' for u, n, _ in us[:6])}{' …' if len(us) > 6 else ''} "
                          f"({len(us)} units of this book carry its lesson): dig-a harness refresh {slug} UNIT --by NAME" if us else "no unit of this book carries its lesson"))
            continue
        out.append(f"PROJECT REACH: {x['slug']} comment {x['comment']} (p{x['page']}): {x['text'][:140]}"
                   + (f" [{here}]" if here else "") + " - the same may hold in this book: backfill such cases at your book step")
    return out


def book_reach_causes(slug) -> list[dict]:
    """Comments of this book whose cause reaches the whole book and whose complaint is still open: what the book's next improvement step
    takes (R44, R63). Each: {comment, page, text, elsewhere (other pages, as counted when it was answered), complaints [ids]}."""
    from . import viewer
    out = []
    cs = complaints(slug)
    for c in viewer.comments(slug):
        cause = comment_cause(slug, c["id"])
        r = comment_reach(slug, c["id"], cause)
        if r["reach"] != "book":
            continue
        ids = [x for x in (cause or {}).get("complaint") or [] if x in cs and cs[x]["status"] in ("open", AWAITING)]
        if ids:
            out.append({"comment": c["id"], "page": c.get("page"), "text": " ".join(str(c.get("text") or "").split()),
                        "elsewhere": r.get("elsewhere"), "complaints": ids})
    return out


def book_reach_lines(slug) -> list[str]:
    """`harness status`, `harness next` and the step's brief: one line per book-reach comment waiting for the book's step."""
    return [f"BOOK REACH: comment {x['comment']} (p{x['page']}): the same holds on "
            + (f"{x['elsewhere']} other pages" if x["elsewhere"] is not None else "other pages (not counted)")
            + f" of this book; complaint {', '.join(x['complaints'])} open, for the book's improvement step: {x['text'][:120]}"
            for x in book_reach_causes(slug)]


def unit_comments(slug, unit) -> list[dict]:
    """Open comments on a unit's pages (R19): what the agent must read and answer before the unit is settled."""
    from . import viewer
    pages = set(unit.get("pages") or [])
    return [c for c in viewer.comments(slug, open_only=True) if not pages or c.get("page") in pages]


# ---- long steps: a lock, and a recheck that only redoes what changed (project step 14) ----------------------------------

class Busy(lib.FolioError):
    pass


class step_lock:
    """One `harness improve` (per book) or `project improve` at a time. The lock is an flock on a file, so a run that is killed (an agent's
    shell limit) frees it at once; a second copy started meanwhile is refused with who holds it and since when (French and Mulhall started
    improve twice when the first outlasted the shell)."""

    def __init__(self, path: Path, what: str):
        self.path, self.what, self.f = path, what, None

    def __enter__(self):
        import fcntl
        import json
        import os
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "a+", encoding="utf-8")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.f.seek(0)
            held = self.f.read().strip()
            self.f.close()
            try:
                info = json.loads(held)
                who = f"pid {info.get('pid')}, {info.get('by')}, since {str(info.get('at'))[:19]}"
            except ValueError:
                who = "another process"
            raise Busy(f"{self.what} is already running ({who}). Wait for it: it prints each unit as it passes, and records the step "
                       "before the long recheck, so nothing is lost if it is cut off. Do not start a second copy.")
        self.f.seek(0)
        self.f.truncate()
        self.f.write(json.dumps({"pid": os.getpid(), "at": lib.now(), "by": lib.who(None)}))
        self.f.flush()
        return self

    def __exit__(self, *exc):
        import fcntl
        try:
            self.f.seek(0)
            self.f.truncate()
            fcntl.flock(self.f, fcntl.LOCK_UN)
        finally:
            self.f.close()


def improve_lock(slug):
    return step_lock(lib.source_dir(slug) / ".improve.lock", f"`dig-a harness improve {slug}`")


def project_lock():
    return step_lock(lib.home() / ".project-improve.lock", "`dig-a project improve`")


_LOGS = {"harness-log.jsonl", "complaints.jsonl", "comments.jsonl", "benchmark.jsonl", "reviews-imported.jsonl", "skims.jsonl", "asks.jsonl", "notes.md"}
_SKIP_DIRS = {"pages", "method", "brief-history", "__pycache__"}


def _stat_sig(paths) -> list:
    out = []
    for p in paths:
        try:
            s = p.stat()
            out.append((str(p), s.st_mtime_ns, s.st_size))
        except OSError:
            pass
    return out


def code_signature() -> str:
    """diga's own code: a change to a check reruns every unit."""
    import hashlib
    root = Path(__file__).resolve().parent
    return hashlib.sha1(repr(_stat_sig(sorted(root.rglob("*.py")))).encode()).hexdigest()[:16]


def read_outside_units(slug) -> list[int]:
    """The pdf pages that hold extracted elements and belong to no unit (R99): read before the book had its units, or beside them.
    Nothing refreshes them and the loop that settles leftovers does not see them (IIA 1938-39: 80 of 148 read pages)."""
    d = lib.source_dir(slug) / "pages"
    if not d.is_dir():
        return []
    read = {int(p.name) for p in d.iterdir() if p.is_dir() and p.name.isdigit() and any(p.iterdir())}
    try:
        in_units = {p for u in load(slug)["unit"] for p in (u.get("pages") or [])}
    except Exception:          # noqa: BLE001
        return []
    return sorted(read - in_units)


def left_out_pages(slug) -> set[int]:
    """The pdf pages a `left_out` entry in method/*.toml names (they waive the unheld-lines check)."""
    left_out = []
    for f in (lib.source_dir(slug) / "method").glob("*.toml"):
        def walk(d):
            for k, v in d.items():
                if isinstance(v, dict):
                    walk(v)
                elif k == "left_out":
                    left_out.extend(v if isinstance(v, list) else [v])
        try:
            walk(tomllib.loads(f.read_text()))
        except tomllib.TOMLDecodeError:
            continue
    named = set()            # pages a left_out entry names: "pdf 362", "pdf 362, 363, 366", "pdf 350-353", "p368"
    for text in map(str, left_out):
        # an entry `dig-a left-out` wrote says its pages first ("pdf 191-291: why"): only those; the why may name other pages (the
        # scan that is read instead), which are not left out (Censo c002: 101 pages of the book waived by a why's "pdf 191-291")
        head = LEFT_OUT_HEAD.match(text)
        named |= pdf_pages_in(head.group(1) if head else text)
    return named


LEFT_OUT_HEAD = re.compile(r"^\s*(pdf\s+\d+(?:\s*[-–]\s*\d+)?(?:\s*,\s*\d+(?:\s*[-–]\s*\d+)?)*)\s*:")


def book_signature(slug) -> str:
    """What a unit's checks read beyond its pages: the book's scripts, lists and harness.toml (not its logs), and dig-a's code."""
    import hashlib
    src = lib.source_dir(slug)
    files = [p for p in sorted(src.iterdir()) if p.is_file() and p.name not in _LOGS and not p.name.startswith(".")]
    for d in sorted(src.iterdir()):
        if d.is_dir() and d.name not in _SKIP_DIRS:
            files += sorted(p for p in d.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    return hashlib.sha1((code_signature() + repr(_stat_sig(files))).encode()).hexdigest()[:16]


def unit_signature(slug, unit, book_sig: str, left_out: set[int]) -> str:
    """The unit's content and what its checks read: every file of its pages (events, readings, pins), the stored words, rough layer
    and layout of its pages, the left-out pages among them, the book's own files and dig-a's code. Equal signature: same verdict."""
    import hashlib
    src, cache = lib.source_dir(slug), lib.home() / "cache" / lib.source(slug)["slug"]
    files = []
    for p in sorted(set(unit["pages"])):
        d = src / "pages" / f"{p:04d}"
        if d.is_dir():
            files += sorted(x for x in d.rglob("*") if x.is_file())
        files += [cache / sub / f"p{p:04d}.json" for sub in ("words", "ocr", "layout")]
    return hashlib.sha1((book_sig + repr(sorted(left_out & set(unit["pages"]))) + repr(_stat_sig(files))
                         + repr(sorted((k, unit.get(k)) for k in ("pages", "tables", "kind")))).encode()).hexdigest()[:16]


def _recheck_path(slug):
    return lib.home() / "cache" / lib.source(slug)["slug"] / "recheck.json"


def remember_pass(slug, uid, sig):
    import json
    p = _recheck_path(slug)
    p.parent.mkdir(parents=True, exist_ok=True)
    d = lib.read_json(p) or {}
    d[uid] = {"sig": sig, "at": lib.now()}
    tmp = p.with_suffix(f".{__import__('os').getpid()}.tmp")
    tmp.write_text(json.dumps(d, indent=0))
    tmp.replace(p)


def _verify_one(slug: str, uid: str):
    """(problems, seconds) of one accepted unit, in a process of its own (recheck)."""
    t0 = time.time()
    h = load(slug)
    unit = next(u for u in h["unit"] if u["id"] == uid)
    return verify(slug, unit, h), time.time() - t0


def recheck(slug, h, st, say, full: bool = False) -> dict:
    """Recheck every accepted unit under today's checks. A unit whose signature (its pages' files, the book's scripts, dig-a's code) is
    the one it last passed with is not run again (`full` runs all). Prints each unit as it goes; remembers each pass at once, so a run
    that is cut off keeps what it did. Returns {units, failing, skipped, run, sec, failed: [ids]}."""
    t0 = time.time()
    todo = [(uid, u) for uid, u in st.items() if u["state"] == "done" and u["unit"].get("kind") != "plan"]
    known = {} if full else (lib.read_json(_recheck_path(slug)) or {})
    bsig, lo = book_signature(slug), left_out_pages(slug)
    out = {"units": len(todo), "failing": 0, "skipped": 0, "run": 0, "failed": []}
    # the units that must be run again are verified on several processes (a recheck of every book after a change to dig-a took 40
    # minutes one unit at a time); the results are read in the units' order, so what is printed and remembered is as before
    sigs = {uid: unit_signature(slug, u["unit"], bsig, lo) for uid, u in todo}
    torun = [(uid, u) for uid, u in todo if (known.get(uid) or {}).get("sig") != sigs[uid]]
    results: dict = {}
    workers = min(len(torun), int(os.environ.get("DIGA_RECHECK_WORKERS") or min(12, os.cpu_count() or 1)))
    if workers > 1:
        from concurrent.futures import ProcessPoolExecutor
        try:
            with ProcessPoolExecutor(max_workers=workers) as ex:
                futs = {uid: ex.submit(_verify_one, slug, uid) for uid, _ in torun}
                results = {uid: f.result() for uid, f in futs.items()}
        except Exception as e:          # noqa: BLE001  (no pool here, or a worker died: one at a time, as before)
            say(f"  (recheck in parallel not possible: {type(e).__name__}: {e}; one unit at a time)")
            results = {}
    for i, (uid, u) in enumerate(todo, 1):
        sig = sigs[uid]
        if (known.get(uid) or {}).get("sig") == sig:
            out["skipped"] += 1
            say(f"  unit {uid} unchanged since it passed ({i}/{len(todo)})")
            continue
        t1 = time.time()
        problems, dt = results[uid] if uid in results else (verify(slug, u["unit"], h), None)
        t1 = t1 if dt is None else time.time() - dt
        out["run"] += 1
        if problems:
            out["failing"] += 1
            out["failed"].append(uid)
            say(f"{uid}: no longer passes ({i}/{len(todo)})")
            for p in problems[:6]:
                say(f"  {p}")
        else:
            remember_pass(slug, uid, sig)
            say(f"  unit {uid} passes ({i}/{len(todo)}, {time.time() - t1:.0f} s)")
    out["sec"] = round(time.time() - t0, 1)
    return out


def structure_backfill(slug) -> dict:
    """R1 backfill: the live tables of the book's done units, with and without a recorded printed header, in unit order (oldest first):
    {"tables": n, "recorded": n, "said_none": n, "todo": [(unit id, Element)]}. A table with no header whose print someone said has
    none (`dig-a header REF --none "why"`, the rule hand-in's faithful check reads) is settled, counted in said_none, not to do.
    Book steps backfill a few per step (docs/harness.md)."""
    from .refresh import no_header_said
    h, st, _ = state(slug)
    out = {"tables": 0, "recorded": 0, "said_none": 0, "todo": []}
    seen = set()
    for uid, u in st.items():
        if u["state"] != "done" or u["unit"].get("kind") == "plan":
            continue
        for e in all_elements(slug, pages=u["unit"]["pages"]):
            if str(e.ref) in seen or e.ref.element in ("head", "footnotes", "marks", "text", "contents") or re.match(r"raw|scratch|trial|tmp", e.ref.element, re.I):
                continue
            seen.add(str(e.ref))
            es = e.state()
            if es["kind"] != "table" or not es["rows"]:
                continue
            out["tables"] += 1
            if es.get("header"):
                out["recorded"] += 1
            elif no_header_said(e):
                out["said_none"] += 1
            else:
                out["todo"].append((uid, e))
    return out
