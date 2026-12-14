"""Is dig-a improving, and is it improving by itself? (R42)

Per book and per day (or per wave: the stretch between two of the book's improvement steps), from the logs alone:

- units done, minutes per unit (claimed to done), dollars per unit (costs.jsonl, diga.cost);
- first-reading error: figures wrong in the model's first readings, judged against the settled content (`dig-a quality`'s numbers:
  rows paired by label, failed tries left out, only tables somebody looked at), binned by the day the first reading was made;
- errors caught: settled-value changes (correct, drop) sorted by what found them: at unit time a check (a doubt a check raised on the
  cell before the change), a second reading, or the agent's own look; after the unit was accepted a recheck (a check's doubt raised
  after acceptance), a reviewer (a comment on the page open at the time, or a doubt `found_by` a reviewer), or a later look;
- doubts: open doubts and held digits per done unit, at the end of the bin;
- coverage: tables of done units pinned at their current version, and with a recorded printed header, at the end of the bin;
- benchmark: the last score in the bin; steps: book and project steps with what they claimed to change, and what they expected to move.

Rebuilt from the logs each time (nothing here is a source of truth) and written to library/progress.jsonl.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import statistics
from collections import defaultdict

from . import lib
from .items import working_copy

SKIP_EL = ("head", "footnotes", "marks", "text", "contents")
VISION_READER_PREFIXES = ("vlm", "diga-suite", "diga-vlm")


def is_vision_reader(reader: str | None) -> bool:
    """Whether a first reading came from a vision model (cloud VLM or local dig-a neural model)."""
    r = str(reader or "").strip().lower()
    return r.startswith(VISION_READER_PREFIXES)


def _is_vision_first(entry: dict) -> bool:
    return bool(entry.get("vlm")) or is_vision_reader(entry.get("reader"))
HELD = re.compile(r"\d\?|\?\d|^\s*\?+\s*$")
CHECK_RX = re.compile(r"^(check|identity|pin|unclaimed|book[-_ ]?check)|check", re.I)
READING_RX = re.compile(r"^(disagreement|vote|sample|reader|textlayer|workbook)", re.I)
REVIEWER_RX = re.compile(r"^review", re.I)
COMMENT_SLACK_S = 3 * 3600        # a correction up to 3 h after a comment's last answer still counts as the comment's

# What each number means and which way is better (used to say a step moved it, and to rank what got worse or stayed flat).
METRICS = {
    "units": ("units done", +1),
    "min_per_unit": ("minutes per unit, median (claimed to done)", -1),
    "usd_per_unit": ("API-equivalent $ per unit, median (diga.cost)", -1),
    "pictures_per_unit": ("pictures the unit's agent opened, median (R108: the readers read first)", -1),
    "first_error_vlm": ("share of figures wrong in model first readings", -1),
    "first_error_all": ("share of figures wrong in all first readings (model, typed, OCR)", -1),
    "caught_checks_share": ("share of unit-time corrections a check pointed at", +1),
    "after_recheck": ("settled values changed after acceptance because a recheck raised a doubt", 0),
    "after_reviewer": ("settled values changed after acceptance because a reviewer found them", -1),
    "open_doubts_per_unit": ("open doubts per done unit", -1),
    "held_per_unit": ("held digits per done unit", -1),
    "pin_share": ("share of done units' tables pinned at their current version", +1),
    "structure_share": ("share of done units' tables with a recorded printed header", +1),
    "benchmark": ("benchmark: share of figures wrong", -1),
    "no_structure": ("legacy gap: done units' tables with no recorded printed header", -1),
    "not_pinned": ("legacy gap: done units' tables not pinned at their current version", -1),
    "pages_unpinned": ("legacy gap: pages of done units with a table not pinned at its version", -1),
}
GAP_NAMES = {"no_structure": "tables without printed structure", "not_pinned": "tables not pinned at their version",
             "pages_unpinned": "pages with an unpinned table"}


def ts(s) -> float | None:
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def day(t: float) -> str:
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%d")


def run_pictures(slug: str, run_id: str | None) -> int | None:
    """R108: how many pictures the agent of a run opened (runner.looks_of: recorded in run.json, else counted from the transcript
    once and kept in the book's cache). None when the run or its transcript is not there."""
    if not run_id:
        return None
    rj = lib.home() / "runs" / slug / run_id / "run.json"
    run = lib.read_json(rj) if rj.is_file() else None
    if not run:
        return None
    if run.get("looks"):
        return run["looks"].get("pictures")
    cache = lib.cache_dir(slug) / "run-looks.json"
    kept = lib.read_json(cache) if cache.is_file() else None
    kept = kept if isinstance(kept, dict) else {}
    if run_id in kept:
        return kept[run_id]
    from . import runner
    lk = runner.looks_of({**run, "dir": str(rj.parent)})
    if lk is None:
        return None
    kept[run_id] = lk["pictures"]
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(kept), encoding="utf-8")
    except OSError:
        pass
    return lk["pictures"]


# ---- facts: everything the bins are counted from ------------------------------------------------------------------------------

def facts(slug: str) -> dict:
    """The raw facts of one book, each with its time (epoch seconds)."""
    from . import harness as H
    from .element import CHANGING, all_elements
    out = {"slug": slug, "units": [], "first": [], "corrections": [], "issues": [], "held": [], "tables": [], "bench": [], "steps": []}
    try:
        h = H.load(slug)
        hevs = H.events(slug)
    except lib.DigaError:
        h, hevs = {"unit": []}, []
    units = {u["id"]: u for u in h.get("unit", [])}
    costs = {}
    for r in lib.read_jsonl(lib.source_dir(slug) / "costs.jsonl"):
        if r.get("status") == "done":
            costs[r["unit"]] = r.get("total_usd")
    claimed, accepted_at = {}, {}
    for e in hevs:
        t = ts(e.get("at"))
        if e["event"] == "claimed":
            claimed[e.get("unit")] = t
        elif e["event"] == "done" and e.get("unit") in units and units[e["unit"]].get("kind") != "plan":
            if e["unit"] in accepted_at:       # a unit's done logged twice counts once
                continue
            accepted_at[e["unit"]] = t
            t0 = claimed.get(e["unit"])
            out["units"].append({"unit": e["unit"], "at": t, "min": round((t - t0) / 60, 1) if t0 and t >= t0 else None,
                                 "usd": costs.get(e["unit"]), "pictures": run_pictures(slug, e.get("run"))})
        elif e["event"] == "improved":
            out["steps"].append({"kind": "book", "at": t, "what": e.get("what"), "expects": e.get("expects"),
                                 "reading_trial": e.get("reading_trial") or (e.get("reading_trial_record") or {}).get("change")})
    refresh_win = defaultdict(list)     # R51: a refresh of an accepted unit: its pages, from the claim to the finish
    open_ref = {}
    for e in hevs:
        if e["event"] == "refresh_claimed":
            open_ref[e.get("unit")] = ts(e.get("at"))
        elif e["event"] in ("refreshed", "refresh_released") and e.get("unit") in open_ref:
            t0, t1 = open_ref.pop(e["unit"]), ts(e.get("at"))
            for p in (units.get(e["unit"]) or {}).get("pages") or []:
                refresh_win[p].append((t0, t1))
            if e["event"] == "refreshed":
                out.setdefault("refreshes", []).append({"unit": e["unit"], "at": t1, "min": round((t1 - t0) / 60, 1) if t0 and t1 else None})
    for u, t0 in open_ref.items():
        for p in (units.get(u) or {}).get("pages") or []:
            refresh_win[p].append((t0, float("inf")))
    page_accept = {}
    for uid, t in accepted_at.items():
        for p in units[uid].get("pages") or []:
            page_accept[p] = min(t, page_accept.get(p, t))
    out["accepted_pages"] = sorted(page_accept.items(), key=lambda x: x[1])
    # comments: when each was made and until when it was being answered
    try:
        from . import viewer
        cms = viewer.comments(slug)
    except Exception:          # noqa: BLE001  (a book with no comments file, or the viewer module busy being edited)
        cms = []
    windows = defaultdict(list)
    for c in cms:
        t0 = ts(c.get("at"))
        ends = [ts(x.get("at")) for x in c.get("answers") or [] if ts(x.get("at"))]
        t1 = (max(ends) + COMMENT_SLACK_S) if ends and not c.get("open") else float("inf")
        if t0 and c.get("page") is not None:
            windows[int(c["page"])].append((t0, t1))
    # elements
    for el in all_elements(slug):
        name = el.ref.element
        if name in SKIP_EL or working_copy(name):
            continue
        evs = el.events()
        if not evs:
            continue
        kind, read_header = None, None
        for e in evs:
            if e["event"] == "adopt":
                try:
                    rd = el.reading(e["reading"])
                except lib.DigaError:
                    continue
                kind = rd.get("kind")
                if rd.get("header") and read_header is None:
                    read_header = ts(e["at"])       # a typed table whose ^N lines carried the printed header
        if kind != "table":
            continue
        acc = page_accept.get(el.ref.page)
        issues = {}
        for e in evs:
            if e["event"] == "issue":
                issues[e["id"]] = {"at": ts(e["at"]), "row": e.get("row"), "col": e.get("col"), "found_by": str(e.get("found_by") or ""), "closed": None}
            elif e["event"] == "resolve" and e.get("issue") in issues and issues[e["issue"]]["closed"] is None:
                issues[e["issue"]]["closed"] = ts(e["at"])
        for i in issues.values():
            out["issues"].append({"at": i["at"], "closed": i["closed"], "page": el.ref.page})
        versions, pins, header_at = [], [], read_header
        for e in evs:
            t = ts(e["at"])
            if e["event"] in CHANGING:
                versions.append(t)
            if e["event"] == "pinned" and e.get("version") is not None:
                pins.append((t, int(e["version"])))
            if e["event"] in ("header", "header_cell") and (e.get("cells") or e.get("cell")):
                header_at = min(header_at or t, t)
            if e.get("marking_only"):        # a correction of the formatting alone (c053): the value the reading gave stood
                continue
            if e["event"] == "correct":
                if HELD.search(str(e.get("after") or "")):
                    out["held"].append({"at": t, "cell": (str(el.ref), e.get("row"), e.get("col")), "held": True})
                elif HELD.search(str(e.get("before") or "")):
                    out["held"].append({"at": t, "cell": (str(el.ref), e.get("row"), e.get("col")), "held": False})
            if e["event"] in ("correct", "drop"):
                kind = _cause(e, t, acc, issues, windows.get(el.ref.page, []))
                if kind.startswith("after_") and kind != "after_reviewer" and any(a <= t <= b for a, b in refresh_win.get(el.ref.page, [])):
                    kind = "after_refresh"
                out["corrections"].append({"at": t, "page": el.ref.page, "kind": kind})
        out["tables"].append({"ref": str(el.ref), "page": el.ref.page, "first": ts(evs[0]["at"]), "versions": versions, "pins": pins,
                              "header": header_at})
    # first readings (quality's own numbers)
    from . import cli
    try:
        for r in cli.quality_rows(slug):
            if r.get("failed") or not r.get("seen") or not r.get("total"):
                continue
            out["first"].append({"at": ts(r.get("first_at")), "vlm": is_vision_reader(r.get("reader")), "total": r["total"], "wrong": r["wrong"],
                                 "ref": r.get("ref")})
    except lib.DigaError:
        pass
    for b in lib.read_jsonl(lib.source_dir(slug) / "benchmark.jsonl"):
        if b.get("trial") or not b.get("figures"):
            continue
        out["bench"].append({"at": ts(b["at"]), "wrong": b["wrong"], "figures": b["figures"], "robust": robust_total(b)})
    return out


def _cause(e: dict, t: float, acc: float | None, issues: dict, windows: list) -> str:
    """What led to one settled-value change (see the module's docstring)."""
    row, col = e.get("row"), e.get("col")
    before = [i for i in issues.values() if i["at"] and i["at"] <= t and (i["row"] in (row, None)) and (col is None or i["col"] in (col, None))
              and (i["closed"] is None or i["closed"] >= t - 60)]
    # a check's doubt often sits on another cell than the slip (check:sum on the total, the slip on an addend): an open check doubt
    # anywhere on the table when the value changed counts as the check pointing at it
    table_checks = [i for i in issues.values() if i["at"] and i["at"] <= t and (i["closed"] is None or i["closed"] >= t - 60)
                    and CHECK_RX.search(i["found_by"])]
    if acc is None or t <= acc:
        if any(CHECK_RX.search(i["found_by"]) for i in before) or table_checks:
            return "unit_checks"
        if any(READING_RX.search(i["found_by"]) for i in before):
            return "unit_readings"
        return "unit_look"
    if any(REVIEWER_RX.search(i["found_by"]) for i in before) or any(t0 <= t <= t1 for t0, t1 in windows):
        return "after_reviewer"
    if any(i["at"] > acc for i in before + table_checks if CHECK_RX.search(i["found_by"])):
        return "after_recheck"
    return "after_other"


# ---- one window ----------------------------------------------------------------------------------------------------------------

def window(F: dict, t0: float, t1: float) -> dict:
    """The numbers of one book for events in [t0, t1) and stocks at t1."""
    us = [u for u in F["units"] if t0 <= u["at"] < t1]
    mins = [u["min"] for u in us if u["min"] is not None]
    usd = [u["usd"] for u in us if u.get("usd") is not None]
    pics = [u["pictures"] for u in us if u.get("pictures") is not None]
    fv = [f for f in F["first"] if f["at"] and t0 <= f["at"] < t1 and _is_vision_first(f)]
    fa = [f for f in F["first"] if f["at"] and t0 <= f["at"] < t1]
    cor = defaultdict(int)
    for c in F["corrections"]:
        if t0 <= c["at"] < t1:
            cor[c["kind"]] += 1
    unit_time = cor["unit_checks"] + cor["unit_readings"] + cor["unit_look"]
    done_units = sum(1 for u in F["units"] if u["at"] < t1)
    open_d = sum(1 for i in F["issues"] if i["at"] and i["at"] < t1 and (i["closed"] is None or i["closed"] >= t1))
    held = {}
    for x in sorted(F["held"], key=lambda x: x["at"]):
        if x["at"] < t1:
            held[x["cell"]] = x["held"]
    acc_pages = {p for p, t in F["accepted_pages"] if t < t1}
    tabs = [x for x in F["tables"] if x["page"] in acc_pages and x["first"] and x["first"] < t1]
    pinned, unpinned_pages = 0, set()
    for x in tabs:
        v = sum(1 for t in x["versions"] if t < t1)
        pv = [p for t, p in x["pins"] if t < t1]
        ok = bool(pv) and pv[-1] >= v
        pinned += ok
        if not ok:
            unpinned_pages.add(x["page"])
    struct = sum(1 for x in tabs if x["header"] and x["header"] < t1)
    bench = [b for b in F["bench"] if b["at"] < t1]          # the score standing at the end of the bin (a step may skip an unchanged one)
    bench_new = sum(1 for b in F["bench"] if t0 <= b["at"] < t1)
    r = {
        "units": len(us),
        "min_per_unit": round(statistics.median(mins), 1) if mins else None,
        "usd_per_unit": round(statistics.median(usd), 2) if usd else None,
        "pictures_per_unit": round(statistics.median(pics), 1) if pics else None,
        "first_vlm": [sum(f["wrong"] for f in fv), sum(f["total"] for f in fv), len(fv)],
        "first_error_vlm": _share(fv),
        "first_all": [sum(f["wrong"] for f in fa), sum(f["total"] for f in fa), len(fa)],
        "first_error_all": _share(fa),
        "caught": dict(cor),
        "caught_checks_share": round(cor["unit_checks"] / unit_time, 3) if unit_time else None,
        "after_recheck": cor["after_recheck"], "after_reviewer": cor["after_reviewer"], "after_other": cor["after_other"],
        "after_refresh": cor["after_refresh"], "refreshes": sum(1 for x in F.get("refreshes", []) if t0 <= x["at"] < t1),
        "done_units": done_units,
        "open_doubts": open_d, "held": sum(held.values()),
        "open_doubts_per_unit": round(open_d / done_units, 2) if done_units else None,
        "held_per_unit": round(sum(held.values()) / done_units, 2) if done_units else None,
        "tables": len(tabs), "pinned": pinned, "structured": struct,
        "pin_share": round(pinned / len(tabs), 3) if tabs else None,
        "structure_share": round(struct / len(tabs), 3) if tabs else None,
        "no_structure": len(tabs) - struct, "not_pinned": len(tabs) - pinned, "pages_unpinned": len(unpinned_pages),
        "benchmark": round(bench[-1]["wrong"] / bench[-1]["figures"], 4) if bench else None,
        "benchmark_score": [bench[-1]["wrong"], bench[-1]["figures"]] if bench else None,
        "benchmark_robust": bench[-1]["robust"] if bench else None,
        "benchmark_runs": bench_new,
        "steps": [{"kind": s["kind"], "at": day(s["at"]) if s["at"] else None, "what": (s.get("what") or "")[:300], "expects": s.get("expects")}
                  for s in F["steps"] if s["at"] and t0 <= s["at"] < t1],
    }
    return r


def legacy_gaps(slug: str, F: dict | None = None) -> dict:
    """R44: what older work lacks today, as numbers to drive down: done units' tables with no recorded printed header, tables not pinned
    at their current version, pages with such a table."""
    w = window(F or facts(slug), 0, float("inf"))
    out = {k: w[k] for k in ("tables", "no_structure", "not_pinned", "pages_unpinned")}
    try:            # today's numbers: the same source as `harness status`
        cv = coverage_now(slug)
        out.update({k: cv[k] for k in ("tables", "no_structure", "pages_unpinned", "pages_never_pinned", "pages_pin_outdated")})
    except Exception:      # noqa: BLE001  (the history's own count stands)
        pass
    return out


def coverage_now(slug: str) -> dict:
    """What done units lack today, the one source for `harness status` and `dig-a progress` (R1, R2, R5, R44): tables of done units with
    and without a recorded printed header (structure --backfill), pages never pinned (repin) or pinned by older code (pin.outdated), pages
    with no layout or word boxes."""
    from . import cli, harness as H, pin
    bf = H.structure_backfill(slug)
    plan = cli._repin_plan([slug])
    led = lib.read_json(lib.home() / "cache" / slug / "repin.json") or {}
    unp = {r["page"] for r in plan if any(x.startswith("never pinned") for x in r["why"])} | {int(k) for k, v in led.items() if not v.get("ok", True)}
    oldp = {p for _, p, _ in pin.outdated(slug)}
    return {"tables": bf["tables"], "recorded": bf["recorded"], "said_none": bf["said_none"], "no_structure": len(bf["todo"]),
            "pages_never_pinned": len(unp), "pages_pin_outdated": len(oldp), "pages_unpinned": len(unp | oldp),
            "pages_no_layout": sum(1 for r in plan if "no layout" in r["why"] or "no word boxes" in r["why"]), "repin_pages": len(plan)}


def _share(rows) -> float | None:
    tot = sum(f["total"] for f in rows)
    return round(sum(f["wrong"] for f in rows) / tot, 4) if tot else None


def bins(F: dict, by: str, since: float | None = None, now: float | None = None) -> list[tuple[str, float, float]]:
    """[(label, t0, t1)]: one per UTC day, or one per wave (from one improvement step of the book to the next)."""
    now = now or dt.datetime.now(dt.timezone.utc).timestamp()
    times = [u["at"] for u in F["units"]] + [c["at"] for c in F["corrections"]] + [f["at"] for f in F["first"] if f["at"]]
    if not times:
        return []
    start = min(times)
    now = max(now, max(times) + 1)
    if by == "wave":
        cuts = [s["at"] for s in F["steps"] if s["kind"] == "book" and s["at"]]
        edges = [start - 1] + sorted(cuts) + [now + 1]
        out = [(f"wave {i}", a, b) for i, (a, b) in enumerate(zip(edges, edges[1:])) if b > a]
    else:
        d0 = dt.datetime.fromtimestamp(start, dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        out = []
        while d0.timestamp() <= now:
            d1 = d0 + dt.timedelta(days=1)
            out.append((d0.strftime("%Y-%m-%d"), d0.timestamp(), d1.timestamp()))
            d0 = d1
    return [b for b in out if since is None or b[2] > since]


def book_progress(slug: str, by: str = "day", since: float | None = None, F: dict | None = None) -> list[dict]:
    F = F or facts(slug)
    return [{"book": slug, "bin": by, "label": lab, "from": dt.datetime.fromtimestamp(a, dt.timezone.utc).isoformat(timespec="minutes"),
             "to": dt.datetime.fromtimestamp(b, dt.timezone.utc).isoformat(timespec="minutes"), **window(F, a, b)} for lab, a, b in bins(F, by, since)]


def build(books: list[str] | None = None, since: float | None = None, write: bool = True) -> dict:
    """Every book's progress by day and by wave, the project steps, and the benchmark noise; written to library/progress.jsonl."""
    from . import harness as H
    books = books or H.books()
    rows, noise = [], {}
    for b in books:
        F = facts(b)
        rows += book_progress(b, "day", since, F) + book_progress(b, "wave", since, F)
        n = benchmark_noise(b)
        if n:
            noise[b] = n
    steps = [{"at": e["at"], "what": e.get("what", "")[:400], "expects": e.get("expects"), "by": e.get("by")}
             for e in H.project_events() if e["event"] == "project_improved"]
    out = {"built": lib.now(), "rows": rows, "project_steps": steps, "benchmark_noise": noise}
    if write and books == H.books() and since is None:
        p = lib.home() / "progress.jsonl"
        tmp = p.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in
                               [{"kind": "built", "at": out["built"], "benchmark_noise": noise}] + [{"kind": "row", **r} for r in rows]
                               + [{"kind": "project_step", **s} for s in steps]), encoding="utf-8")
        tmp.replace(p)
    return out


# ---- benchmark robustness (R43) ------------------------------------------------------------------------------------------------

def bad_run(wrong: int | None, others: list[int], total: int, present: float | None = None) -> str | None:
    """Why one benchmark read of a table is degenerate, or None. `others`: the other reads' wrong counts; `present`: the share of the
    settled figures found anywhere in the read (multiset). Measured on the history: French p110/imp read 195 and 2 wrong of 212,
    p155/left 192 and 12 of 193, Indisch p302/t213 53 and 11 of 206, while ordinary reads of one table differ by at most ~15."""
    if wrong is None:
        return "no reading"
    if total and present is not None and present < 0.2:
        return "empty or unreadable"
    if total and present is not None and present >= 0.8 and wrong >= 0.3 * total:
        return "rows shifted (the figures are there, on other lines)"
    good = [o for o in others if o is not None]
    if good and wrong > 3 * min(good) + max(10, 0.05 * total):
        return f"far more wrong than the other read ({wrong} against {min(good)})"
    return None


def robust(runs: list[int]) -> int | None:
    """One table's score from its good reads: the better of two, the median of three or more."""
    runs = [r for r in runs if r is not None]
    if not runs:
        return None
    if len(runs) <= 2:
        return min(runs)
    return int(statistics.median(runs))


def robust_total(rec: dict) -> int | None:
    """A benchmark record's total scored robustly: each table's runs, degenerate ones out (judged as `bad_run` would), better of two or
    median of three. Records made before runs were kept score their mean (no better is known)."""
    if rec.get("robust") is not None:
        return rec["robust"]
    runs, per = rec.get("runs") or {}, rec.get("per") or {}
    if not per:
        return None
    tot = 0
    for ref, v in per.items():
        if not v or v[0] == "failed":
            continue
        rs = runs.get(ref)
        if not rs:
            tot += v[0]
            continue
        good = [r for i, r in enumerate(rs) if not bad_run(r, rs[:i] + rs[i + 1:], v[1])] or rs
        tot += robust(good)
    return tot


def benchmark_noise(slug: str) -> dict | None:
    """How much a book's benchmark moves when nothing that matters changed: the spread of consecutive robust totals in its history
    (90th percentile of |difference|, at least 2 figures). A trial must beat its baseline by more than this to count."""
    hist = [b for b in lib.read_jsonl(lib.source_dir(slug) / "benchmark.jsonl") if not b.get("trial") and b.get("figures")]
    hist = [b for b in hist if not (b.get("failed"))]
    if len(hist) < 3:
        return None
    figures = statistics.mode(b["figures"] for b in hist)
    tots = [robust_total(b) for b in hist if b["figures"] == figures]
    tots = [t for t in tots if t is not None]
    if len(tots) < 3:
        return None
    diffs = sorted(abs(a - b) for a, b in zip(tots, tots[1:]))
    p90 = diffs[min(len(diffs) - 1, int(round(0.9 * (len(diffs) - 1))))]
    means = [b["wrong"] for b in hist if b["figures"] == figures]
    mdiffs = sorted(abs(a - b) for a, b in zip(means, means[1:]))
    return {"figures": figures, "records": len(tots), "robust_median": statistics.median(tots), "robust_min": min(tots), "robust_max": max(tots),
            "noise": max(2, p90), "noise_share": round(max(2, p90) / figures, 4),
            "mean_scored_noise": mdiffs[min(len(mdiffs) - 1, int(round(0.9 * (len(mdiffs) - 1))))]}


# ---- did a step move what it said it would? ---------------------------------------------------------------------------------------

def parse_expects(text: str | None) -> list[tuple[str, int]]:
    """'first_error_vlm:down, min_per_unit:down' -> [(metric, -1), …]; refuses names it does not know."""
    out = []
    for part in re.split(r"[,;]\s*", text or ""):
        if not part.strip():
            continue
        m = re.match(r"\s*([a-z_]+)\s*[:=]?\s*(up|down|\+|-)?\s*$", part.strip())
        if not m or m.group(1) not in METRICS:
            raise lib.DigaError(f"--expects: '{part.strip()}' is not 'METRIC:up|down'; metrics: {', '.join(METRICS)}")
        d = m.group(2) or ("down" if METRICS[m.group(1)][1] < 0 else "up")
        out.append((m.group(1), 1 if d in ("up", "+") else -1))
    return out


def all_books_window(Fs: list[dict], t0: float, t1: float) -> dict:
    """The numbers over every book for one window: shares pooled (figures over figures), medians over the units, counts summed."""
    ws = [window(F, t0, t1) for F in Fs]
    out = {"units": sum(w["units"] for w in ws)}
    mins = [u["min"] for F in Fs for u in F["units"] if t0 <= u["at"] < t1 and u["min"] is not None]
    usd = [u["usd"] for F in Fs for u in F["units"] if t0 <= u["at"] < t1 and u.get("usd") is not None]
    out["min_per_unit"] = round(statistics.median(mins), 1) if mins else None
    out["usd_per_unit"] = round(statistics.median(usd), 2) if usd else None
    pics = [u["pictures"] for F in Fs for u in F["units"] if t0 <= u["at"] < t1 and u.get("pictures") is not None]
    out["pictures_per_unit"] = round(statistics.median(pics), 1) if pics else None
    for k, key in (("first_error_vlm", "first_vlm"), ("first_error_all", "first_all")):
        w_, t_ = sum(w[key][0] for w in ws), sum(w[key][1] for w in ws)
        out[k] = round(w_ / t_, 4) if t_ else None
        out[key] = [w_, t_]
    ut = sum(w["caught"].get(k, 0) for w in ws for k in ("unit_checks", "unit_readings", "unit_look"))
    out["caught_checks_share"] = round(sum(w["caught"].get("unit_checks", 0) for w in ws) / ut, 3) if ut else None
    for k in ("after_recheck", "after_reviewer", "after_other", "after_refresh", "refreshes"):
        out[k] = sum(w.get(k, 0) for w in ws)
    du = sum(w["done_units"] for w in ws)
    out["open_doubts_per_unit"] = round(sum(w["open_doubts"] for w in ws) / du, 2) if du else None
    out["held_per_unit"] = round(sum(w["held"] for w in ws) / du, 2) if du else None
    tb = sum(w["tables"] for w in ws)
    out["pin_share"] = round(sum(w["pinned"] for w in ws) / tb, 3) if tb else None
    out["structure_share"] = round(sum(w["structured"] for w in ws) / tb, 3) if tb else None
    for k in ("no_structure", "not_pinned", "pages_unpinned"):
        out[k] = sum(w[k] for w in ws)
    bs = [w["benchmark"] for w in ws if w["benchmark"] is not None]
    out["benchmark"] = round(statistics.mean(bs), 4) if bs else None
    return out


def moved(before, after, sign: int, tol: float = 0.1) -> str:
    """'better', 'worse', 'flat' or 'unknown' for one number, given which way is better (`sign`)."""
    if before is None or after is None:
        return "unknown"
    if sign == 0:
        return "changed" if before != after else "flat"
    d = after - before
    if abs(d) <= tol * max(abs(before), abs(after), 1e-9) or (isinstance(before, int) and abs(d) < 2):
        return "flat"
    return "better" if d * sign > 0 else "worse"


def step_effects(Fs: list[dict] | None = None) -> list[dict]:
    """For the last project step that said what it expected to move: each number in the stretch before it (back to the step before)
    and since. Shown by `project feedback`."""
    from . import harness as H
    steps = [e for e in H.project_events() if e["event"] == "project_improved"]
    if not steps:
        return []
    last = steps[-1]
    exp = last.get("expects") or []
    if not exp:
        return [{"step": last["at"], "note": "the last project step said nothing about which numbers it expected to move"}]
    Fs = Fs or [facts(b) for b in H.books()]
    t = ts(last["at"])
    t_prev = ts(steps[-2]["at"]) if len(steps) > 1 else t - 86400
    a, b = all_books_window(Fs, t_prev, t), all_books_window(Fs, t, float("inf"))
    out = []
    for name, sign in [(x[0], x[1]) if isinstance(x, list) else parse_expects(x)[0] for x in exp]:
        v = moved(a.get(name), b.get(name), METRICS[name][1] or sign)
        hit = "as expected" if (v == "better" and (METRICS[name][1] or sign) == sign) else ("against" if v == "worse" else "not moved")
        out.append({"step": last["at"], "metric": name, "means": METRICS[name][0], "expected": "up" if sign > 0 else "down",
                    "before": a.get(name), "since": b.get(name), "verdict": v, "against_expectation": hit,
                    "units_before": a["units"], "units_since": b["units"]})
    return out


# ---- what to work on next (project steps choose for themselves) ------------------------------------------------------------------

def open_requests() -> list[dict]:
    p = lib.home().parent / "docs" / "requests.md"
    out = []
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\|\s*(R\d+)\s*\|\s*(.*?)\s*\|\s*(open|partial)\b(.*)\|\s*$", line)
        if m:
            rest = m.group(4)
            op = re.search(r"Open:\s*(.*)$", rest)
            out.append({"id": m.group(1), "text": m.group(2), "status": m.group(3), "open_part": (op.group(1).strip(" |") if op else "")})
    return out


_WORDS = re.compile(r"[a-zà-ÿ][a-zà-ÿ:_-]{3,}")
_STOP = set("with that this from have does when then than they their there were what which into only also each more other still here pages page "
            "table tables unit units brief dig-a again nothing beyond agent agents check checks cell cells column columns".split())


def _toks(t: str) -> set:
    return {w for w in _WORDS.findall((t or "").lower()) if w not in _STOP}


def _similar(a: set, b: set) -> bool:
    return bool(a and b) and len(a & b) / len(a | b) >= 0.3


def ranked(Fs: list[dict] | None = None, now: float | None = None) -> list[dict]:
    """What a project step should work on, ranked: open requests, complaints (by reports, books and age; reviewer-found ones higher),
    and numbers that got worse or stayed flat over the last waves. Items the coordinator added are listed too, marked as theirs."""
    from . import harness as H
    now = now or dt.datetime.now(dt.timezone.utc).timestamp()
    items = []
    for r in open_requests():
        if r["status"] == "open":
            items.append({"score": 40, "kind": "request", "id": r["id"], "text": r["text"][:300], "why": "an open maintainer request"})
        else:
            items.append({"score": 18, "kind": "request", "id": r["id"], "text": (r["open_part"] or r["text"])[:300],
                          "why": "a partial maintainer request" + (": what is still open" if r["open_part"] else "")})
    # complaints, grouped across books by their words
    groups: list[dict] = []
    for slug in H.books():
        cmap = H.comment_complaints(slug)
        from_comment = {k for v in cmap.values() for k in v}
        for c in H.complaints(slug).values():
            if not H.is_open(c):
                continue
            if c["scope"] != "dig-a" and len(c["units"]) < 2 and c["id"] not in from_comment:
                continue
            first = _complaint_first_at(slug, c["id"])
            tk = _toks(c["text"])
            g = next((g for g in groups if _similar(g["toks"], tk) and g["awaiting"] == (c["status"] == H.AWAITING)), None)
            if g is None:
                g = {"toks": tk, "books": set(), "ids": [], "reports": 0, "first": first, "diga": False, "reviewer": False, "text": c["text"],
                     "awaiting": c["status"] == H.AWAITING, "fix": []}
                groups.append(g)
            if c["status"] == H.AWAITING:          # the fix is in dig-a: say which refreshes close it
                cm = next((k for k, v in H.comment_complaints(slug).items() if c["id"] in v), None)
                g["fix"].append(H.refresh_fix_line(slug, c["id"], cm, [slug]))
            g["books"].add(slug)
            g["ids"].append(f"{slug} {c['id']}")
            g["reports"] += len(c["units"])
            g["first"] = min(x for x in (g["first"], first) if x) if (g["first"] or first) else None
            g["diga"] |= c["scope"] == "dig-a"
            g["reviewer"] |= c["id"] in from_comment
            g.setdefault("claims", []).append(H.claim_mark(c))     # R57: a claim about dig-a is shown as unverified, refuted…
    for g in groups:
        age_h = (now - g["first"]) / 3600 if g["first"] else 0
        score = 4 * g["reports"] + 10 * (len(g["books"]) - 1) + min(age_h / 6, 12) + (12 if g["diga"] else 0) + (15 if g["reviewer"] else 0)
        if g["awaiting"]:      # not dig-a work any more: a book's refresh work, ranked below what still needs dig-a
            score = score / 2
        items.append({"score": round(score, 1), "kind": "complaint" + (" from a reviewer" if g["reviewer"] else "") + (", fix ready" if g["awaiting"] else ""),
                      "id": ", ".join(g["ids"][:4]),
                      "text": ("; ".join(g["fix"]) + " — was: " if g["fix"] else "") + next((m for m in g.get("claims") or [] if m), "") + g["text"][:300],
                      "why": f"{g['reports']} reports in {len(g['books'])} book{'s' if len(g['books']) > 1 else ''}, open {age_h:.0f} h"
                             + (", needs dig-a" if g["diga"] else "") + (", a reviewer found an error the checks missed" if g["reviewer"] else "")})
    Fs = Fs if Fs is not None else [facts(b) for b in H.books()]
    # R44: comments whose cause reaches every book, with the count of the same gap in each book
    gaps = {F["slug"]: legacy_gaps(F["slug"], F) for F in Fs}
    for x in H.project_reach_causes():
        kinds = H.gap_kinds(x["text"] + " " + " ".join(t for _, _, t in x["complaints"]))
        counts = {b: sum(g[k] for k in kinds) for b, g in gaps.items()} if x["legacy"] else {}
        if not (x["open"] or any(counts.values())):
            continue
        tot = sum(counts.values())
        per = "; ".join(f"{GAP_NAMES[k]}: " + ", ".join(f"{b} {g[k]}" for b, g in sorted(gaps.items(), key=lambda kv: -kv[1][k]) if g[k])
                        for k in kinds) if x["legacy"] else ""
        aw = x.get("awaiting") or []
        fix = "; ".join(H.refresh_fix_line(x["slug"], cid, x["comment"], [x["slug"]]) for cid in aw)
        score = 45 + (10 if x["open"] else 0) + min(tot / 50, 20)
        items.append({"score": round(score / 2 if aw and len(aw) == len(x["complaints"]) else score, 1),
                      "kind": "comment with project reach" + (", fix ready" if aw else ""),
                      "id": f"{x['slug']} {x['comment']}" + (f" ({', '.join(c for c, _, _ in x['complaints'])})" if x["complaints"] else ""),
                      "text": (fix + " — was: " if fix else "") + x["text"][:260], "counts": counts, "gaps": kinds, **({"fix": fix} if fix else {}),
                      "why": "a reviewer's comment that holds beyond its page" + (f"; {per}" if per else "")
                             + ("; its complaint is open" if x["open"] else "")})
    # numbers that got worse or stayed flat (last three waves of each book)
    for F in Fs:
        ws = book_progress(F["slug"], "wave", F=F)
        ws = [w for w in ws if w["units"]][-3:]
        if len(ws) < 2:
            continue
        for name, base in (("first_error_vlm", 30), ("min_per_unit", 14), ("usd_per_unit", 14), ("open_doubts_per_unit", 10), ("no_structure", 12),
                           ("held_per_unit", 8), ("structure_share", 10), ("pin_share", 8), ("benchmark", 22)):
            vals = [w.get(name) for w in ws if w.get(name) is not None]
            if len(vals) < 2:
                continue
            drivers = ""
            if name.startswith("first_error"):
                # a wave judges few figures: the newest waves are pooled until they judged enough (300), never dropped (the newest
                # FAO wave, 0.9% of 234, was left out and a two-day-old wave stood as 'the last' one)
                key, vals, acc, span = name.replace("first_error", "first"), [], [0, 0], []
                for w in reversed(ws):
                    fw = w.get(key) or [0, 0]
                    acc, span = [acc[0] + fw[0], acc[1] + fw[1]], span + [w]
                    if acc[1] >= 300:
                        vals.insert(0, acc[0] / acc[1])
                        if len(vals) == 1:
                            newest = span
                        acc, span = [0, 0], []
                if len(vals) < 2:
                    continue
                # the tables that carry the newest number, so the item says where to look
                t0, t1 = ts(newest[-1].get("from")), ts(newest[0].get("to"))
                fs = sorted((f for f in F["first"] if f["at"] and t0 is not None and t1 is not None and t0 <= f["at"] < t1 and f["wrong"]
                             and (_is_vision_first(f) or key == "first_all")), key=lambda f: -f["wrong"])
                if fs:
                    drivers = "; most wrong in " + ", ".join(f"{str(f.get('ref') or '?').split('/', 1)[-1]} {f['wrong']}/{f['total']}" for f in fs[:3]) \
                        + f" (newest wave ends {str(newest[0].get('to') or '')[:10]})"
            v = moved(vals[0], vals[-1], METRICS[name][1])
            at_best = (METRICS[name][1] < 0 and vals[-1] == 0) or (METRICS[name][1] > 0 and name.endswith("share") and vals[-1] >= 0.999)
            if v in ("worse", "flat") and not (v == "flat" and at_best):
                items.append({"score": base + (8 if v == "worse" else 0), "kind": "progress", "id": f"{F['slug']} {name}",
                              "text": f"{METRICS[name][0]}: {_fmt(vals[0], name)} → {_fmt(vals[-1], name)} over the last {len(vals)} waves ({v}){drivers}",
                              "why": f"a number that {'got worse' if v == 'worse' else 'did not move'}"})
        rv = sum(w["after_reviewer"] for w in ws)
        if rv:
            items.append({"score": 20 + 2 * rv, "kind": "progress", "id": f"{F['slug']} after_reviewer",
                          "text": f"{rv} settled values changed after acceptance because a reviewer found them (last {len(ws)} waves)",
                          "why": "errors the checks let through"})
    # R45: explanations coded 'other' (no reason code fit): a recurring one becomes a new code (reasons.toml + backfill)
    from . import reasons
    for g in reasons.others([F["slug"] for F in Fs]):
        if g["count"] < 2 and len(g["books"]) < 2:
            continue
        items.append({"score": 14 + 3 * g["count"] + 6 * (len(g["books"]) - 1), "kind": "reason 'other'", "id": ", ".join(g["items"][:3]),
                      "text": g["text"][:260],
                      "why": f"{g['count']} doubts in {len(g['books'])} book{'s' if len(g['books']) > 1 else ''} explained as 'other' "
                             f"({'/'.join(g['axes'])}): add a code to reasons.toml and backfill (docs/harness.md)"})
    since = max((e["at"] for e in H.project_events() if e["event"] == "project_improved"), default="")
    for e in H.project_events():
        if e["event"] == "coordinator_item" and e["at"] > since:
            items.append({"score": e.get("weight", 20), "kind": "from the coordinator", "id": e["at"][:16], "text": e["text"], "why": "from the coordinator"})
    return sorted(items, key=lambda x: -x["score"])


def _complaint_first_at(slug, cid):
    for e in lib.read_jsonl(lib.source_dir(slug) / "complaints.jsonl"):
        if e.get("id") == cid and e.get("event") == "new":
            return ts(e.get("at"))
    return None


SHARES = {"first_error_vlm", "first_error_all", "caught_checks_share", "pin_share", "structure_share", "benchmark"}


def _fmt(v, name: str | None = None) -> str:
    if v is None:
        return "–"
    if name in SHARES:
        return f"{v:.1%}"
    return f"{v:g}" if isinstance(v, (int, float)) else str(v)


# ---- printing ----------------------------------------------------------------------------------------------------------------------

COLS = [("units", "units", 5), ("min/u", "min_per_unit", 6), ("$/u", "usd_per_unit", 6), ("pics/u", "pictures_per_unit", 6),
        ("1st err vlm", "first_error_vlm", 11),
        ("1st err all", "first_error_all", 11), ("chk%", "caught_checks_share", 5), ("recheck", "after_recheck", 7),
        ("review", "after_reviewer", 6), ("doubts/u", "open_doubts_per_unit", 8), ("held/u", "held_per_unit", 6),
        ("pin", "pin_share", 5), ("struct", "structure_share", 6), ("no-str", "no_structure", 6), ("unpin", "not_pinned", 5),
        ("bench", "benchmark", 6)]


def table_lines(rows: list[dict], steps: bool = False) -> list[str]:
    out = []
    hdr = f"{'book':24} {'bin':10} " + " ".join(f"{h:>{w}}" for h, _, w in COLS)
    out.append(hdr)
    for r in rows:
        cells = []
        for _, k, w in COLS:
            v = r.get(k)
            if k == "first_error_vlm" and r.get("first_vlm") and r["first_vlm"][1]:
                s = f"{v:.1%}/{r['first_vlm'][1]}"
            elif k == "first_error_all" and r.get("first_all") and r["first_all"][1]:
                s = f"{v:.1%}/{r['first_all'][1]}"
            elif k in ("pin_share", "structure_share", "caught_checks_share", "benchmark") and v is not None:
                s = f"{v:.0%}" if k != "benchmark" else f"{v:.1%}"
            else:
                s = _fmt(v, k)
            cells.append(f"{s:>{w}}")
        out.append(f"{r['book'][:24]:24} {r['label'][:10]:10} " + " ".join(cells))
        st = r.get("steps") or []
        if steps and st:
            for s in st:
                out.append(f"{'':35}step: {s['what'][:110]}" + (f"  [expects {s['expects']}]" if s.get("expects") else ""))
        elif st:
            out.append(f"{'':35}{len(st)} improvement step{'s' if len(st) > 1 else ''}")
    return out


def trend_line(slug: str, F: dict | None = None) -> str | None:
    """One line for `harness status`: the last wave against the one before, on the numbers that matter most."""
    ws = [w for w in book_progress(slug, "wave", F=F) if w["units"]]
    if not ws:
        return None
    a, b = (ws[-2] if len(ws) > 1 else None), ws[-1]

    def pair(k):
        return f"{_fmt(a.get(k), k) if a else '–'}→{_fmt(b.get(k), k)}"
    parts = [f"units {pair('units')}", f"min/unit {pair('min_per_unit')}", f"$/unit {pair('usd_per_unit')}",
             f"pictures/unit {pair('pictures_per_unit')}",
             f"1st-reading error (model) {pair('first_error_vlm')}", f"after acceptance: recheck {b['after_recheck']}, reviewer {b['after_reviewer']}",
             f"doubts/unit {pair('open_doubts_per_unit')}", f"pinned {pair('pin_share')}", f"structure {pair('structure_share')}"]
    if b.get("benchmark_score") or (a and a.get("benchmark_score")):
        parts.append(f"benchmark {pair('benchmark')}")
    return f"progress (wave {len(ws) - 1 if a else 0}→{len(ws)}, dig-a progress {slug}): " + "; ".join(parts)


def viewer_json(slug: str | None = None) -> dict:
    """For a viewer panel (R42): the rows of library/progress.jsonl (by day and by wave), the noise of each benchmark, project steps.
    Built fresh when the file is missing."""
    p = lib.home() / "progress.jsonl"
    if not p.exists():
        build()
    recs = lib.read_jsonl(p)
    rows = [r for r in recs if r.get("kind") == "row" and (slug is None or r["book"] == slug)]
    built = next((r for r in recs if r.get("kind") == "built"), {})
    return {"built": built.get("at"), "metrics": {k: {"means": v[0], "better": "up" if v[1] > 0 else "down" if v[1] < 0 else "neither"}
                                                   for k, v in METRICS.items()},
            "rows": rows, "benchmark_noise": built.get("benchmark_noise", {}), "project_steps": [r for r in recs if r.get("kind") == "project_step"]}
