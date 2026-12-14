from __future__ import annotations

import shutil
import textwrap
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Purpose:
    title: str
    why: str
    common: bool = False


def common(p: Purpose) -> Purpose:
    return replace(p, common=True)


BOOK = Purpose("The book", "register a scanned book and record what it is")
MAP = Purpose("The map and names", "what the book holds, on which pages, and under which names")
SEE = Purpose("See the page", "the scan, its words, and what is read of it; these change no table")
READ = Purpose("Read", "read a page into an element, keep every reading, compare the readings, and repair a reading")
DOUBT = Purpose("Doubts and evidence", "raise and list doubts, and gather what the print and the readers show about them")
SETTLE = Purpose("Settle", "correct a cell, or say what stands and what to use while a doubt stays open")
STRUCTURE = Purpose("Structure", "a table's printed heads, row roles, spans, columns, and marks")
PLACE = Purpose("Place", "where each cell is printed, and the printed lines that no element holds")
HAND_IN = Purpose("Hand-in and the harness", "units, runs, the checks at hand-in, method files, and complaints")
PEOPLE = Purpose("The library and the viewer", "the shared copy of the books, and what people see and answer")
RESULTS = Purpose("Use the results", "export, summaries, and questions to the library")
TOOL = Purpose("dig-a itself", "measure dig-a and try changes to it")
RETIRED = Purpose("Retired", "these do nothing now; each says what to use instead")

ORDER = (BOOK, MAP, SEE, READ, DOUBT, SETTLE, STRUCTURE, PLACE, HAND_IN, PEOPLE, RESULTS, TOOL, RETIRED)


def group_of(p: Purpose) -> Purpose:
    return replace(p, common=False)


def groups(commands: dict) -> list:
    by: dict = {g: [] for g in ORDER}
    for name, (p, line) in commands.items():
        by[group_of(p)].append((not p.common, name, line))
    return [(g, [(n, l) for _, n, l in sorted(by[g])]) for g in ORDER if by[g]]


def help_text(prog: str, description: str, commands: dict, width: int | None = None) -> str:
    width = width or max(shutil.get_terminal_size().columns - 2, 60)
    pad = max(len(n) for n in commands) + 5
    out = [f"usage: {prog} COMMAND [ARGS ...]", "", textwrap.fill(" ".join(description.split()), width), "",
           textwrap.fill("Commands by purpose, in the order a page goes through them. In each group, the commands "
                         "marked * come first: they make most of the calls agents make.", width),
           f"`{prog} COMMAND --help` says what a command takes."]
    for g, cmds in groups(commands):
        out += ["", textwrap.fill(f"{g.title}: {g.why}", width)]
        for name, line in cmds:
            mark = "*" if commands[name][0].common else " "
            out += textwrap.wrap(" ".join(line.split()), width, initial_indent=f"{mark} {name:<{pad - 2}}",
                                 subsequent_indent=" " * pad, break_on_hyphens=False)
    return "\n".join(out) + "\n"
