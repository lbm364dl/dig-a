from __future__ import annotations

import argparse
import difflib
import re
import sys
from dataclasses import dataclass
from typing import Callable

from . import argforms, lib


@dataclass(frozen=True)
class Need:
    flags: tuple
    any: bool = False
    when: str = ""
    test: Callable | None = None
    by_state: bool = False
    key: str = ""


def given(a, dest: str) -> bool:
    v = getattr(a, dest, None)
    return v not in (None, False, [], "", ())


def _has(a, flag: str) -> bool:
    return given(a, _dest(flag))


def _dest(flag: str) -> str:
    return DEST.get(flag, flag.lstrip("-").replace("-", "_"))


DEST = {"--in": "into", "--with": "with_", "--settled-by": "settled_by", "--as": "role", "--from": "from_ref"}

FIELDS = ("--relation", "--same", "--crop", "--read", "--candidates", "--fact-file")

def _other(a) -> bool:
    return any("other" in str(getattr(a, k, None) or "").split(",") for k in ("why", "evidence"))


def _flag_needs_why(a) -> bool:
    from . import reasons
    return not reasons.why_of_check(a.found_by) and reasons.check_of(a.found_by) == "look"


NEEDS: dict[str, list[Need]] = {
    "hold": [Need(("--decision",) + FIELDS, any=True),
             Need(("--to",), when="the cell holds no ? yet", by_state=True, key="to")],
    "decide": [Need(("--decision", "--settled-by") + FIELDS, any=True),
               Need(("--settled-by",), when="--with", test=lambda a: _has(a, "--with")),
               Need(("--use",), when="--settled-by", test=lambda a: _has(a, "--settled-by")),
               Need(("--why",), when="the doubt has no reason code yet", by_state=True, key="why"),
               Need(("--evidence",), when="--use, on a doubt that says nothing of what it rests on", by_state=True, key="evidence"),
               Need(("--why", "--evidence"), when="a --with cell with no open doubt", by_state=True, key="with"),
               Need(("--crop",), when="--settled-by read: or untold: (a look at the dpi the scan needs)", by_state=True, key="crop"),
               Need(("--issue",), when="REF a whole line or element", by_state=True, key="issue")],
    "confirm": [Need(("--propose",), when="--outcome other", test=lambda a: a.outcome == "other"),
                Need(("--note",), when="--why or --evidence other", test=_other),
                Need(("--issue", "--note"), when="--resettle", test=lambda a: _has(a, "--resettle")),
                Need(("--why",), when="--outcome 'misprint kept', on a doubt with no reason code", by_state=True, key="why"),
                Need(("--issue", "--no-doubt", "--rows"), any=True, when="REF has no open doubt of its own, or several",
                     by_state=True, key="which")],
    "fix": [Need(("--seen-with",), when="--with: one for each --with cell", test=lambda a: _has(a, "--with"))],
    "pin": [Need(("--box", "--auto", "--clear"), any=True, when="REF a row or cell, without --status, --faults, --list, --reviewed, --sheet or --right",
                 by_state=True, key="cell")],
    "view": [Need(("ref", "--list"), any=True)],
    "crossread": [Need(("--open",), when="REF an element, not cells or a row",
                       test=lambda a: bool(a.ref) and all(len(str(r).split("/")) == 3 for r in a.ref) and not a.list)],
    "name": [Need(("--printed", "--ours"), any=True, when="an element with no name yet", by_state=True, key="name")],
    "flag": [Need(("--why",), when="--found-by names no check", test=_flag_needs_why)],
    "limit": [Need(("--why", "--what", "--seen"), when="a new limit (--pages)", test=lambda a: _has(a, "--pages")),
              Need(("--column", "--region"), any=True, when="a new limit (--pages)", test=lambda a: _has(a, "--pages")),
              Need(("--reason",), when="--drop", test=lambda a: _has(a, "--drop")),
              Need(("--seen",), when="--whole", test=lambda a: _has(a, "--whole"))],
    "diagnose": [Need(("--from-issue", "--crop", "--sum", "--from-reading"), any=True),
                 Need(("--rows", "--cols"), any=True),
                 Need(("--shift",), when="--kind shift", test=lambda a: a.kind == "shift")],
    "slips": [Need(("--from-issue", "--crop", "--sum", "--from-reading"), any=True, when="--diagnose", test=lambda a: _has(a, "--diagnose")),
              Need(("--rows", "--cols"), any=True, when="--diagnose", test=lambda a: _has(a, "--diagnose")),
              Need(("--shift",), when="--diagnose --kind shift", test=lambda a: _has(a, "--diagnose") and a.kind == "shift")],
    "move": [Need(("--map", "--from-col"), any=True),
             Need(("--shift",), when="--from-col with no other --to-col", by_state=True, key="shift"),
             Need(("--crop", "--sum"), any=True, when="the page's words place none of the moved figures", by_state=True, key="seen")],
    "adopt": [Need(("--answers",), when="it replaces what a reader read", by_state=True, key="answers")],
    "reread": [Need(("--answers",), when="--adopt replaces what a reader read", by_state=True, key="answers"),
               Need(("--bands",), when="--second", test=lambda a: _has(a, "--second")),
               Need(("--box",), when="--blocks on a part with no region recorded", by_state=True, key="box")],
    "import": [Need(("--answers",), when="--adopt replaces what a reader read", by_state=True, key="answers"),
               Need(("--columns",), when="--lines on a table", test=lambda a: _has(a, "--lines") and a.kind != "text"),
               Need(("--no-reader", "--from"), any=True, when="figures no reader read", by_state=True, key="reader")],
    "amend": [Need(("--answers",), when="it replaces what a reader read", by_state=True, key="answers")],
    "readings": [Need(("--settle-strong",), when="--apply", test=lambda a: _has(a, "--apply"))],
    "reconcile": [Need(("--accept",), when="--because", test=lambda a: _has(a, "--because"))],
    "first-look": [Need(("--seen",), when="--in-print", test=lambda a: _has(a, "--in-print"))],
    "part": [Need(("--of", "--none"), any=True, when="--rows", test=lambda a: _has(a, "--rows")),
             Need(("--kind",), when="--rows-from-roles", test=lambda a: _has(a, "--rows-from-roles")),
             Need(("--parent",), when="--rows-from-roles on an element part of no item", by_state=True, key="parent")],
    "structure": [Need(("--seen",), when="--apply", test=lambda a: _has(a, "--apply"))],
    "block": [Need(("--part", "--text"), any=True, when="--add", test=lambda a: _has(a, "--add")),
              Need(("--part", "--in", "--box"), any=True, when="a block of the reading (not --add)", by_state=True, key="what")],
    "looked": [Need(("--seen", "--because"), when="--item", test=lambda a: _has(a, "--item") and not _has(a, "--withdraw")),
               Need(("--held-by", "--not-print", "--garbled-of", "--untold"), any=True, when="an item of a printed line no part holds",
                    by_state=True, key="line")],
    "complaints": [Need(("--text", "--same", "--nothing"), any=True, when="--file", test=lambda a: _has(a, "--file")),
                   Need(("--how",), when="--fixed or --rejected", test=lambda a: _has(a, "--fixed") or _has(a, "--rejected")),
                   Need(("--verified", "--refuted"), any=True, when="--claim", test=lambda a: _has(a, "--claim")),
                   Need(("--refuted",), when="--in-part", test=lambda a: _has(a, "--in-part"))],
    "span": [Need(("--to", "--down"), any=True, when="not --clear", test=lambda a: not _has(a, "--clear"))],
    "brace": [Need(("--through",), when="not --clear", test=lambda a: not _has(a, "--clear")),
              Need(("--figure",), when="--of", test=lambda a: _has(a, "--of")),
              Need(("--in", "--margin"), any=True, when="--out-of", test=lambda a: _has(a, "--out-of")),
              Need(("--mark", "--label"), any=True, when="not --clear, no --figure", by_state=True, key="mark"),
              Need(("--label",), when="--in or --margin", by_state=True, key="label")],
    "refs": [Need(("--why",), when="--withdraw", test=lambda a: _has(a, "--withdraw")),
             Need(("--kind",), when="--add", test=lambda a: _has(a, "--add")),
             Need(("--to", "--place", "--external", "--none"), any=True, when="--add", test=lambda a: _has(a, "--add")),
             Need(("--looked",), when="--none", test=lambda a: _has(a, "--none")),
             Need(("--printed",), when="--add of a kind other than note", by_state=True, key="printed"),
             Need(("--why",), when="--place or --none", by_state=True, key="why")],
    "map-set": [Need(("--reason",), when="--same-as", test=lambda a: _has(a, "--same-as"))],
    "reasons": [Need(("--why", "--evidence", "--cites"), any=True, when="--issue", test=lambda a: _has(a, "--issue")),
                Need(("--text",), when="a code is other", test=_other),
                Need(("--issue",), when="REF is an element", test=lambda a: bool(a.ref and "/" in a.ref)
                     and not (a.other or a.coverage or a.backfill))],
    "rename-column": [Need(("--map",), when="no OLD NEW", test=lambda a: not a.old)],
    "legend": [Need(("--at", "--words", "--kind", "--mark"), when="--add", test=lambda a: _has(a, "--add")),
               Need(("--looked",), when="--nowhere", test=lambda a: _has(a, "--nowhere")),
               Need(("--reason",), when="--drop", test=lambda a: _has(a, "--drop")),
               Need(("--form",), when="a mark that is not dots, a dash, parentheses or a type", by_state=True, key="form"),
               Need(("--numbers",), when="kinds that read the figure two ways", by_state=True, key="numbers")],
    "misfit": [Need(("--seen", "--crop", "--because"), when="REF names a line or a cell",
                    test=lambda a: str(a.ref).strip("/").count("/") >= 3 and not any(_has(a, f) for f in ("--withdraw", "--taught", "--refused"))),
               Need(("--how",), when="--withdraw, --taught or --refused", test=lambda a: any(_has(a, f) for f in ("--withdraw", "--taught", "--refused")))],
    "retire": [Need(("--reason",), when="not --dry-run", test=lambda a: not _has(a, "--dry-run"))],
    "harness": [Need(("--report",), when="done (not --dry-run)", test=lambda a: a.action == "done" and not _has(a, "--dry-run"))],
}

EXAMPLE = {
    "--seen": '"the last digit is cut by the gutter"', "--why": "edge-cut", "--evidence": "row-identity", "--use": "2,418,558",
    "--to": '"7?6"', "--rows": "r004..r009", "--cols": "1867,1868", "--decision": '"the column sum gives it"',
    "--reason": '"what was wrong and why"', "--answers": "i004", "--crop": '"600: r012/1870=2,418,558"', "--from-issue": "i004",
    "--sum": '"r001..r010 = r011"', "--from-reading": "vlm-b7b9438d", "--what": '"the leading digits; the last one or two are cut"',
    "--column": "moy_1847_1856", "--region": "900 0 1000 1000", "--pages": "56,58 or 20-578:even", "--issue": "i004",
    "--relation": '"r001..r010 = r011"', "--same": "p49/t8b/r020/1870", "--read": "vlm=59.067", "--candidates": '"6|0"',
    "--fact-file": "FILE", "--settled-by": "sum:r011/1870=r001+r002", "--map": '"r004/X>r005/X"', "--method": '"typed from the crop"',
    "--report": "report.md", "--note": '"…"', "--box": "60 140 960 900", "--title": '"…"', "--basis": '"printed on pdf 56"',
    "--ask": '"what is printed in the last column?"', "--printed": '"Table 57C · Imports"', "--because": '"…"', "--text": '"…"',
}


def _actions(sp) -> dict:
    out = {}
    for act in sp._actions:
        for o in act.option_strings:
            out[o] = act
        if not act.option_strings:
            out[act.dest] = act
    return out


def what(sp, flag: str) -> str:
    act = _actions(sp).get(flag)
    if act is None:
        return ""
    h = re.sub(r"^R\d+[.\d]*:\s*", "", str(act.help or "")).split("; ")[0].strip()
    h = re.sub(r"\s*\([^()]*\)", "", h).strip()
    if "(" in h:
        h = h[:h.index("(")].strip()
    if len(h) > 90:
        h = h[:88].rsplit(" ", 1)[0] + " …"
    ex = EXAMPLE.get(flag)
    if flag in ("--why", "--evidence"):
        from . import reasons
        ex = "|".join(reasons.codes(flag[2:]))
        h = "why the print is as it is" if flag == "--why" else "what the value rests on"
    if act.choices:
        ex = "|".join(map(str, act.choices))
    elif ex is None and act.metavar and not isinstance(act.metavar, tuple):
        ex = str(act.metavar)
    closed = bool(act.choices) or flag in ("--why", "--evidence")
    eg = (f"{flag} one of {ex}" if closed else f"e.g. {flag} {ex}") if ex and flag.startswith("-") else ex
    return ", ".join(x for x in (h, eg) if x)


def _say(sp, flags, any_=False) -> str:
    if any_ and len(flags) > 3:
        first = what(sp, flags[0])
        return f"one of {flags[0]}" + (f" ({first})" if first else "") + " or a field: " + ", ".join(flags[1:]) + \
            f" (e.g. {flags[1]} {EXAMPLE.get(flags[1], '…')})"
    parts = [f"{f} ({w})" if (w := what(sp, f)) else f for f in flags]
    return ("one of " if any_ and len(flags) > 1 else "") + (" or " if any_ else ", ").join(parts)


def _name(sp) -> str:
    return sp.prog.split(" ", 1)[1] if " " in sp.prog else sp.prog


def required_line(sp) -> str:
    name = _name(sp)
    pos = [str(a.metavar or a.dest).upper() if a.nargs not in ("?", "*") else f"[{str(a.metavar or a.dest).upper()}]"
           for a in sp._actions if not a.option_strings and not isinstance(a, argparse._SubParsersAction)]
    req = [a.option_strings[0] for a in sp._actions if a.option_strings and a.required]
    words = " ".join(pos + req) or "nothing"
    more: dict = {}
    for n in NEEDS.get(name, []):
        shown = tuple(f if f.startswith("-") else f.upper() for f in n.flags)
        flags = (" | " if n.any else " ").join(shown) if len(shown) <= 4 else " | ".join(n.flags[:3]) + " | … (" + " ".join(n.flags[3:]) + ")"
        more.setdefault(n.when, []).append(("one of " if n.any and len(n.flags) > 1 else "") + flags)
    return "required: " + words + "".join(f"; {'when ' + w + ': ' if w else ''}{', and '.join(fs)}" for w, fs in more.items())


def missing(sp, flags, any_=False, when: str = "") -> str:
    return "missing: " + _say(sp, flags, any_) + (f"; needed when {when}" if when else "")


def check(a) -> None:
    sp = _subparser(getattr(a, "cmd", None) or "")
    if sp is None:
        return
    for n in NEEDS.get(_name(sp), []):
        if n.by_state or (n.test is not None and not n.test(a)):
            continue
        lacking = [f for f in n.flags if not _has(a, f)]
        if (n.any and len(lacking) == len(n.flags)) or (not n.any and lacking):
            raise lib.DigaError(missing(sp, n.flags if n.any else lacking, n.any, n.when))


def refuse(cmd: str, key: str, detail: str = "") -> lib.DigaError:
    n = next(x for x in NEEDS[cmd] if x.key == key)
    sp = _subparser(cmd)
    return lib.DigaError(missing(sp, n.flags, n.any, n.when) if sp else f"missing: {' or '.join(n.flags)} ({n.when})"
                          + (f". {detail}" if detail else ""))


_SUBS: dict = {}


def _subparser(cmd: str):
    if not _SUBS:
        from . import cli
        p = cli.parser()
        act = next(x for x in p._actions if isinstance(x, argparse._SubParsersAction))
        _SUBS.update(act.choices)
    return _SUBS.get(cmd)


FAMILIES = [
    ("its free text", ("--reason", "--note", "--decision", "--text", "--because", "--comment", "--message", "--why-text", "--explain")),
    ("what the print shows", ("--seen", "--crop", "--what", "--saw")),
    ("the lines", ("--rows", "--row", "--lines", "--line", "--through")),
    ("the columns", ("--cols", "--col", "--column", "--columns", "--from-col", "--to-col")),
    ("the pages", ("--pages", "--page", "--pdf-pages", "--add-pages", "--pdf-page")),
    ("the doubt", ("--issue", "--id", "--answers", "--from-issue")),
    ("the value to use", ("--use", "--to", "--value")),
    ("the reason codes", ("--why", "--evidence")),
]


def nearest(sp, flag: str) -> str:
    own = [o for o in _actions(sp) if o.startswith("--")]
    name = _name(sp)
    for label, fam in FAMILIES:
        if flag in fam:
            hit = [f for f in fam if f in own and f != flag]
            if hit:
                return f"{name} has no {flag}: {' or '.join(hit)} is {label}" + (f" ({what(sp, hit[0])})" if what(sp, hit[0]) else "")
    close = difflib.get_close_matches(flag, own, n=2, cutoff=0.75)
    if close:
        return f"{name} has no {flag}: did you mean {' or '.join(close)}?"
    return f"{name} has no {flag}; its flags: {', '.join(sorted(set(own) - {'--help', '--by'}))}"


def unknown(sp, extras: list[str]) -> str:
    flags = [t.split("=", 1)[0] for t in extras if t.startswith("--")]
    words = [t for t in extras if not t.startswith("-")]
    out = [nearest(sp, f) for f in dict.fromkeys(flags)]
    if words and not flags:
        out.append(f"{_name(sp)} does not take {' '.join(words)[:120]} ({required_line(sp)}; `dig-a usage` gives the forms)")
    return "; ".join(out)


class Parser(argparse.ArgumentParser):

    def format_help(self):
        return required_line(self) + "\n" + super().format_help()

    def error(self, message):
        m = re.match(r"the following arguments are required: (.*)", message)
        if m:
            message = missing(self, [x.strip() for x in m.group(1).split(",")])
        super().error(message)


def _all(p) -> dict:
    act = next(x for x in p._actions if isinstance(x, argparse._SubParsersAction))
    return act.choices


UNIT = ("view", "show", "pin", "issues", "reconcile", "confirm", "decide", "hold", "fix", "key", "check", "diagnose", "move", "glyphs", "readings",
        "read", "reread", "import", "adopt", "crossread", "first-look", "map", "map-add", "map-set", "part", "name", "structure",
        "role", "span", "brace", "limit", "block", "looked", "coverage", "refs", "drop", "rename-column", "flag", "reasons",
        "find", "notes", "trace", "witness", "see", "legend", "amend", "log", "complaints", "misfit", "harness")
REFRESH = UNIT
REVIEW = ("view", "show", "issues", "reconcile", "confirm", "decide", "hold", "fix", "key", "check", "first-look", "readings",
          "crossread", "flag", "reasons", "comments", "trace", "find", "pin", "refs", "looked", "cite", "harness")
STEP = ("complaints", "reading-trial", "harness", "quality", "comments", "structure", "misfit", "judge", "show", "view", "refs", "pin", "lessons")
JUDGE = ("show", "view", "issues", "structure", "pin", "looked", "refs", "lessons", "find", "harness")
WORKER = ("view", "show", "pin", "issues", "reconcile", "confirm", "decide", "hold", "fix", "key", "check", "diagnose", "move", "glyphs",
          "readings", "reread", "import", "adopt", "crossread", "first-look", "map-add", "part", "name", "structure",
          "role", "span", "brace", "limit", "block", "looked", "refs", "drop", "rename-column", "flag", "reasons", "legend", "misfit", "harness")
SHEETS = {"unit": UNIT, "refresh": REFRESH, "review": REVIEW, "step": STEP, "judge": JUDGE, "worker": WORKER}


def _brief_flags(sp) -> str:
    out = []
    for act in sp._actions:
        if not act.option_strings or act.required or act.option_strings[0] in ("--help", "--by"):
            continue
        f = act.option_strings[0]
        if act.choices:
            out.append(f"{f} {'|'.join(map(str, act.choices))}")
        elif act.nargs == 0:
            out.append(f)
        else:
            out.append(f)
    return " ".join(out)


def sheet(p, which: str = "unit", codes: bool = True) -> str:
    cmds = _all(p)
    lines = [f"dig-a usage --for {which}: what each command needs (generated from the parsers; `dig-a COMMAND --help` for the rest)", ""]
    for name in SHEETS[which]:
        sp = cmds.get(name)
        if sp is None:
            continue
        req = required_line(sp)[len("required: "):]
        lines.append(f"{name}: {req}")
    lists = {}
    for name in SHEETS[which]:
        sp = cmds.get(name)
        for act in (sp._actions if sp else []):
            if act.option_strings and act.choices and act.option_strings[0] != "--help":
                lists.setdefault("|".join(map(str, act.choices)), []).append(f"{name} {act.option_strings[0]}")
    lines += ["", "closed lists (R120: none fits: --propose where taken, else dig-a flag REF --why other):"]
    lines += [f"  {', '.join(who)}: {vals}" for vals, who in lists.items()]
    lines += ["", "forms (every command reads them alike):"] + [f"  {k}: {v}" for k, v in argforms.FORMS.items()]
    if codes:
        from . import reasons
        for axis in ("why", "evidence"):
            lines.append(f"  --{axis} codes: {', '.join(reasons.codes(axis))}")
    return "\n".join(lines) + "\n"


def main_sheet(a) -> None:
    from . import cli
    sys.stdout.write(sheet(cli.parser(), a.for_ or "unit"))
