"""An agent's answer to a question its unit's list asks: "I looked, and it is right as it stands" (R58: tools state facts, agents decide).

Some items of a refresh list are facts with a question, not faults: a row that says what the header says, lines the layout sees inside
a table, a line end joined with a space, a part printed in two places. The fact can
be true and the page right. Without a recorded answer such an item stays on the list for ever and its unit never counts as up to date.

`dig-a looked WHERE --item KEY --seen "what is printed" --because "why it stays"` records the answer in the book
(library/sources/<slug>/looked.jsonl, append-only). The item is then left off the list for as long as the fact is the same: its key
is made of what the item is about (its place, the lines and what they say), so a fact that changes asks again and a moved box does not. An answer can be
taken back (`--withdraw`). Only an item that asks can be answered this way; a thing dig-a requires (a name, a pin, a header) cannot.
"""
from __future__ import annotations

import hashlib

from . import lib


def path(slug: str):
    return lib.source_dir(slug) / "looked.jsonl"


def key_of(tag: str, where: str, cells) -> str:
    """The item's key: what it asks (`tag`) and a short digest of where and of which rows or cells."""
    h = hashlib.sha1((where + "|" + ",".join(sorted(str(c) for c in cells or []))).encode("utf-8")).hexdigest()[:8]
    return f"{tag}-{h}"


def answers(slug: str) -> dict:
    """{(where, key): the answer that stands} (a withdrawn answer is gone)."""
    out: dict = {}
    for r in lib.read_jsonl(path(slug)):
        k = (r.get("where"), r.get("key"))
        if r.get("event") == "withdraw":
            out.pop(k, None)
        else:
            out[k] = r
    return out


def add(slug: str, where: str, key: str, seen: str, because: str, by: str, what: str = "", **claim) -> dict:
    """`claim`: what the answer says that a tool can check, kept with it (a printed line's `held_by` units, or `not_print`)."""
    return lib.append_jsonl(path(slug), lambda _: {"event": "looked", "at": lib.now(), "by": by, "where": where, "key": key,
                                                   "what": what, "seen": seen, "because": because,
                                                   **{k: v for k, v in claim.items() if v}})


def withdraw(slug: str, where: str, key: str, by: str, because: str = "") -> dict:
    if (where, key) not in answers(slug):
        raise lib.FolioError(f"no answer {key} recorded for {where}")
    return lib.append_jsonl(path(slug), lambda _: {"event": "withdraw", "at": lib.now(), "by": by, "where": where, "key": key,
                                                   "because": because})
