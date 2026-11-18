"""Reason codes (R45): a closed list of why a digit is held, a doubt raised or a misprint kept (`why`), and what the value
rests on (`evidence`), read from reasons.toml. Commands that write an explanation take `--why CODE[,CODE]` and
`--evidence CODE[,CODE]` beside the free text and refuse an unknown code; checks set theirs from `found_by`.
`other` is the escape hatch: it is counted (`dig-a reasons --other`, `project feedback`) so a project step turns a
recurring one into a new code. `classify` holds the deterministic rules that coded the texts written before the codes."""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

from . import lib

FILE = Path(__file__).with_name("reasons.toml")
AXES = ("why", "evidence")
_CACHE: dict = {}
BACKFILL = "backfill-v1"       # the rule set's name, kept in each `reasons` event it writes


def vocab() -> dict:
    """The vocabulary as read from reasons.toml (re-read when the file changes)."""
    st = FILE.stat()
    key = (st.st_mtime_ns, st.st_size)
    if _CACHE.get("key") != key:
        v = tomllib.loads(FILE.read_text(encoding="utf-8"))
        for axis in ("why", "evidence", "check"):
            for code, d in v.get(axis, {}).items():
                if d.get("group") not in v["groups"]:
                    raise lib.FolioError(f"reasons.toml: {axis}.{code} has group {d.get('group')!r}, not one of {', '.join(v['groups'])}")
        for code, d in v.get("check", {}).items():
            d["_re"] = re.compile(d["match"], re.I)
            if d.get("why") and d["why"] not in v["why"]:
                raise lib.FolioError(f"reasons.toml: check.{code} gives why {d['why']!r}, which is not a why code")
        _CACHE.update(key=key, v=v)
    return _CACHE["v"]


def codes(axis: str) -> list[str]:
    return list(vocab()[axis])


def listing(axis: str) -> str:
    return "; ".join(f"{c} ({d['label']}: {d['means']})" for c, d in vocab()[axis].items())


def parse(axis: str, text: str | None) -> list[str]:
    """'faint,binding' -> ['faint', 'binding']; refuses an unknown code with the list of valid ones."""
    if text is None:
        return []
    got = [c.strip().lower() for c in re.split(r"[,\s]+", text) if c.strip()]
    known = vocab()[axis]
    bad = [c for c in got if c not in known]
    if bad:
        near = [f"'{c}' is not a code; nearest: {n}" for c in bad if (n := nearest(axis, c))]
        raise lib.FolioError(f"unknown --{axis} code{'s' if len(bad) > 1 else ''} {', '.join(bad)}"
                             + (f" ({'; '.join(near)})" if near else "") + f". Valid: {listing(axis)}. "
                             f"If none fits, give '{axis} other' with the text saying why: a project step turns recurring ones into codes.")
    return list(dict.fromkeys(got))


def nearest(axis: str, code: str) -> str | None:
    """The code of `axis` an unknown one most likely meant (c027: 'sum' for 'column-sum'): one that holds it as a whole word
    ('sum' in column-sum), else the closest in spelling; None when nothing is near. Not an alias: the unknown code is refused."""
    import difflib
    known = list(vocab()[axis])
    words = [c for c in known if code in c.split("-")]
    if len(words) == 1:
        return words[0]
    close = difflib.get_close_matches(code, words or known, n=1, cutoff=0.5)
    return close[0] if close else (words[0] if words else None)


def check_of(found_by: str | None) -> str:
    """The check code of a doubt's `found_by` (first match in reasons.toml order; an agent's own look last)."""
    for code, d in vocab()["check"].items():
        if d["_re"].search(found_by or ""):
            return code
    return "look"


def why_of_check(found_by: str | None) -> list[str]:
    """The why code a doubt raised by this means gets by itself (check:sum -> sum-off); [] for an agent's or a person's doubt."""
    w = vocab()["check"].get(check_of(found_by), {}).get("why")
    return [w] if w else []


def union(*lists) -> list[str]:
    return list(dict.fromkeys(c for xs in lists for c in (xs or [])))


def chip(axis: str, code: str) -> dict:
    v = vocab()
    d = v[axis].get(code) or {"label": code, "icon": "help-circle", "group": "other", "means": "a code no longer in the list"}
    g = v["groups"].get(d["group"], {})
    return {"axis": axis, "code": code, "label": d["label"], "icon": d.get("icon"), "group": d["group"], "colour": g.get("colour"), "means": d["means"]}


def view(issue: dict | None) -> dict:
    """What the viewer needs of a doubt's codes: `check`, `why`, `evidence` (codes) and `chips` (check, then why, then evidence,
    each with label, icon, group, colour, means). The free text stays the tooltip."""
    if not issue:
        return {"check": None, "why": [], "evidence": [], "chips": []}
    chk = check_of(issue.get("found_by"))
    why, ev = list(issue.get("why") or []), list(issue.get("evidence") or [])
    return {"check": chk, "why": why, "evidence": ev,
            "chips": [chip("check", chk)] + [chip("why", c) for c in why] + [chip("evidence", c) for c in ev]}


def api() -> dict:
    """The vocabulary for /api/reasons."""
    v = vocab()
    out = {"groups": v["groups"]}
    for axis in ("why", "evidence", "check"):
        out[axis] = {c: {k: x for k, x in d.items() if not k.startswith("_") and k != "match"} for c, d in v[axis].items()}
    return out


# ---- backfill: the texts written before the codes, coded by deterministic rules ----------------------------------------
# Each rule is a regular expression over the explanation (lower case, as written). `why` rules read the doubt's own text
# only when an agent or person raised it (a check's sentence is coded by its found_by), and always the decision and the
# settling note. `evidence` rules read the decision and the note, and the raising text of an agent's own doubt.

RULES = {
    "why": [
        ("not-printed", r"not printed|did not print|(missing|absent) in print|not visible on the scan|digit missing|nothing is printed in the slot|"
                        r"last figure missing|(digit|figure) (lost|absent)"),
        ("binding", r"binding|gutter|\bseam\b|curved dark line"),
        ("edge-cut", r"page edge|right edge|left edge|scan edge|cut (by the page|at the (left|right))|cut off|sliver|(?<!binding )\bclip(?!ped by the seam)"),
        ("faint", r"faint|blur|too light|\bpale\b"),
        ("rule-hides", r"(hidden|hides|cut|crossed|obscured|covered|partly)[^;]{0,30}(?<!binding )\brule\b|\brule\b[^;]{0,20}(hides|hid|cuts|crosses)"),
        ("damaged", r"damaged|broken|cut in both copies|\btorn\b"),
        ("smudge", r"smudge|smear|\bblot|\bstamp\b"),
        ("look-alike", r"(?<![\d.,])\d\s*(?:or|/|vs)\s*\d(?![\d.,])|\d[\d.,]*\s+or\s+\d|alike|told apart|tell apart|glyph confusion|\d glyph"),
        ("rounding", r"\bround(ing|ed)\b|off by one"),
        ("transposed", r"transpos|displaced one line|swapped"),
        ("misprint", r"misprint|book's own slip|printed inconsist"),
        ("false-alarm", r"false (doubt|alarm|failure)|^not an error|; not an error|wrongly treats|not additive|is a guess, not printed|no longer proposes|does not recognise"),
        ("readers-differ", r"two models read|readings? (gave|differ)|second (model )?reading|models? read the last digit differently|"
                           r"band reread gave|first reading (said|gave)"),
        ("sum-off", r"(lines|rows|parts|countries|members|months) (add|sum)[^;]*(printed|totaux|total)[^;]*\b(\d|short|more|less|over|above|below)|"
                    r"printed (sub)?totals?[^;]*\b(above|below|over|short|higher|lower|differs?)\b|does not close|not close|rows exceed|"
                    r"beyond rounding|sum does not|!=|totaux prints|total prints|totaux [\d.,]+ \(clear\)|short of the rows|no choice closes|"
                    r"rows add to [\d.,]+[^;]*(totaux|printed)|unexplained|not summed by the check"),
        ("identity-off", r"fails here|average[s]? (to )?\d[^;]*printed|yield recorded|must be >=|cg (prints [\d.,]+ )?below cs"),
    ],
    "evidence": [
        ("row-identity", r"row identity|row total|row sum|row's parts|\bchain\b|identity [a-z_]+ ?=|row and (the )?column|the row (and|closes)"),
        ("column-sum", r"column (total|sum|adds|closes)|columns? [^;]*\b(add|close)|lines?( above)? add|lines sum|rows add|parts (add|give|sum|above)|"
                       r"\bsums? (closes?|is short|of the column|to total)|block sums? close|clos(es|ing) (with|on|the|it)|(item|block) sum|totaux|"
                       r"total[^;]*\b(supports|needs?|agrees|confirms|closes|is right)\b|(countries|groups|regions|lines|parts) (add|sum)|\bminus\b|"
                       r"add(s)? (up )?(exactly )?to (its|the|\d)|printed total [^;]*= "),
        ("elsewhere", r"facing page|another table|other table|next table|left page|hemisphere|equals? (the )?cg|equal quantit|equal (qty|values?)|"
                      r"same quantity|qty equal|equal to cg|cg (qty|valeur|value|prints)|cs prints|repeated in|monarchy total|activa total|"
                      r"subtotal line|totaal line|java (and madura )?(n |\d)|java \+ outer|java total"),
        ("ratio", r"yield|/ ?hens|proportion|\bratio|average|\bmean\b|weights|price per"),
        ("neighbours", r"neighbou?r|rounded to hundreds|every other general total"),
        ("glyph-trace", r"visible digits|digits agree|fragment|upper halves|upper bowl|\barc\b|stroke|\btick\b|-like|looks like|reads like|shaped like|"
                        r"broken side|narrower than|printed-visible|the digits read"),
        ("close-look", r"\d{3}(\s*-\s*\d{3})?\s*dpi(?! scan)|\bcrop|zoom|re-?seen|re-?read|second look|checked at|as the crop shows"),
        ("other-copy", r"both copies|either copy|both prints|reimpression|in both|\b(18|19)\d\d scan"),
        ("ocr", r"\bocr\b|ocr-traced|two engines"),
        ("model-read", r"\bvlm\b|model|first read|as read|as first read|my reading|\bqwen|the agent's reading|meanwhile reading"),
        ("readings", r"second reading|band reread|readings? gave|three readings|reading (said|gave)"),
        ("text-layer", r"text layer"),
        ("no-support", r"no digit guessed|digit itself is not read|not read from the page|\bnot read\b|not (set|completed|settled)|"
                       r"no (sum|identity|neighbour|printed total|total)|only a guess|do not use|not located|cause not (found|located)|"
                       r"not knowable|unverified|not certain|nothing to sum"),
    ],
}
_RX = {axis: [(c, re.compile(rx, re.I)) for c, rx in rules] for axis, rules in RULES.items()}
_ILLEGIBLE = re.compile(r"illegible|unreadable|not legible|not readable|cannot be read", re.I)
_PRINT = ("not-printed", "binding", "edge-cut", "faint", "rule-hides", "damaged", "smudge")


_TOOL_SENTENCE = re.compile(r"^(states -?[\d.]+, but the|the rough layer finds|'.*' fails here|\d+ cells filled where|this line has figures in \d+ columns|column \S+ has no cell|"
                           r"column \S+ is empty in every|the reader gave this row|two engines read|nothing is printed in the slot|"
                           r"printed in this table's region|reading \S+ (\(|has|lays|does not)|the newly adopted reading|prints [\d.]+%|"
                           r"figures sit up to|no two of)", re.I)
_SUM_TEXT = re.compile(r"(lines|rows|countries|parts) add [\d.,]+[^;]*total|total [\d.,]+ printed|total printed [\d.,]+|\bvs total\b|"
                       r"(lines|countries) add to [\d.,]+, total|(rows|values) add to (about )?[\d.,]+ \(|rows [\d.,]+ \w+ / [\d.,]+ \w+, printed", re.I)
_SLIP = re.compile(r"print slip|printed slip", re.I)


def classify(issue: dict, note: str | None = None, held: bool = False) -> dict:
    """Codes for a doubt written before the codes: {'why': [...], 'evidence': [...]}, each [] when no rule is sure.
    `issue` is the doubt as Element.state keeps it (found_by, reason, decision, outcome); `note` the settling note; `held`:
    the cell holds a '?' (its arithmetic is evidence for the value, not a sum that fails)."""
    fb = issue.get("found_by")
    raised = issue.get("reason") or ""
    if _TOOL_SENTENCE.search(raised.strip()):     # a check's own sentence: coded by its found_by, not by its words
        raised = ""
    said = " ; ".join(x for x in (issue.get("decision"), note) if x)
    text = " ; ".join(x for x in (raised, said) if x)
    why = list(why_of_check(fb))
    why += [c for c, rx in _RX["why"] if rx.search(text) and not (held and c == "sum-off")]
    if not held and _SUM_TEXT.search(text):
        why.append("sum-off")
    if _SLIP.search(text):
        why.append("misprint")
    if not any(c in why for c in _PRINT) and _ILLEGIBLE.search(text):
        why.append("faint")          # illegible with no cause named: the scan does not show it
    if issue.get("outcome") == "misprint kept":
        why.append("misprint")
    if "false-alarm" in why:          # a check that misread the table: nothing else is wrong
        why = ["false-alarm"]
    evidence = [c for c, rx in _RX["evidence"] if rx.search(text)]
    return {"why": union(why), "evidence": union(evidence)}


# ---- coverage, 'other' -------------------------------------------------------------------------------------------------

def all_books() -> list[str]:
    d = lib.home() / "sources"
    return sorted(x.name for x in d.iterdir() if (x / "pages").is_dir()) if d.is_dir() else []


def review_issues(slug: str):
    """(element, issue, kind) for every doubt the review inbox shows: open doubts (held when the cell holds a '?'), misprints kept,
    and decided doubts; printed lines no cell holds (check:unclaimed) are left out, their code is the check's."""
    from .element import all_elements
    held_rx = re.compile(r"\?")
    for el in all_elements(slug):
        evs = el.events()
        st = el.state(events=evs)
        if not st["base"] or st.get("retired"):
            continue
        for i in st["issues"].values():
            if i.get("found_by") == "check:unclaimed":
                continue
            v = (st["rows"].get(i.get("row")) or {}).get(i.get("col")) if i.get("row") and i.get("col") else None
            if i["open"]:
                kind = "held" if v and held_rx.search(v) else "doubt"
            elif i.get("outcome") == "misprint kept":
                kind = "misprint"
            else:
                continue
            yield el, i, kind, evs


def coverage(slugs: list[str]) -> dict:
    """Per book and kind: items, with a why code, with an evidence code, with 'other'."""
    out = {}
    for slug in slugs:
        n = {}
        for _el, i, kind, _ in review_issues(slug):
            c = n.setdefault(kind, {"items": 0, "why": 0, "evidence": 0, "other": 0})
            c["items"] += 1
            c["why"] += bool(i.get("why"))
            c["evidence"] += bool(i.get("evidence"))
            c["other"] += "other" in (i.get("why") or []) + (i.get("evidence") or [])
        if n:
            out[slug] = n
    return out


def others(slugs: list[str]) -> list[dict]:
    """Every doubt coded 'other', with its text, grouped by the words that recur (digits and quotes masked)."""
    groups: dict = {}
    for slug in slugs:
        for el, i, kind, evs in review_issues(slug):
            axes = [a for a in AXES if "other" in (i.get(a) or [])]
            if not axes:
                continue
            text = i.get("other_text") or i.get("decision") or i.get("reason") or ""
            key = re.sub(r"'[^']*'", "'X'", re.sub(r"\d+([.,]\d+)*", "N", text.lower()))[:120]
            g = groups.setdefault(key, {"text": text[:300], "axes": set(), "items": [], "books": set()})
            g["axes"].update(axes)
            g["books"].add(slug)
            g["items"].append(f"{el.ref}/{i.get('row') or ''}/{i.get('col') or ''} {i['id']}".replace("//", "/"))
    return sorted(({**g, "axes": sorted(g["axes"]), "books": sorted(g["books"]), "count": len(g["items"])} for g in groups.values()),
                  key=lambda g: -g["count"])
