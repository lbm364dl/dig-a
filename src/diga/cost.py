"""Cost of the work: agent tokens, wall time, vision-model calls and local GPU time,
per agent run, per unit and per book, as API-equivalent dollars and as a share of the
Claude subscription's weekly limit (R39). See docs/cost.md.

    python -m diga.cost scan                       parse the transcripts (cached by size and mtime)
    python -m diga.cost runs [--today|--since D]   one line per agent run
    python -m diga.cost units BOOK                 one line per unit; writes library/sources/BOOK/costs.jsonl
    python -m diga.cost books                      totals per book
    python -m diga.cost today                      today's summary (or --since/--until)
    python -m diga.cost calibrate [--percent P --at T [--account A]]
Add --json for the viewer.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import re
import statistics
import sys
import tomllib
from collections import Counter, defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

from . import lib, readers

# ---------------------------------------------------------------- prices
# USD per million tokens. Source: the claude-api skill bundled with Claude Code 2.1.322,
# shared/models.md (per-model input/output/cache-read rates) and shared/prompt-caching.md
# ("cache writes cost 1.25x for 5-minute TTL, 2x for 1-hour TTL"; reads ~0.1x except the
# models it lists). Read 2026-11-12. Update this table, PRICE_SOURCE and PRICE_DATE together.
PRICE_DATE = "2026-11-12"
PRICE_SOURCE = ("claude-api skill (Claude Code 2.1.322) shared/models.md + shared/prompt-caching.md; "
                "cache write = 1.25x input (5 min) / 2x (1 h)")
KINDS = ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output")


def _row(inp, read, out, note=""):
    return {"input": inp, "cache_write_5m": inp * 1.25, "cache_write_1h": inp * 2.0, "cache_read": read, "output": out, "note": note}


PRICES = {
    "claude-opus-5-5": _row(4.0, 0.20, 20.0, "models.md: $4/$20, cache reads $0.20"),
    "claude-sonnet-5-5": _row(2.0, 0.10, 10.0, "models.md: $2/$10, cache reads $0.10"),
    "claude-fable-5-2": {**_row(8.0, 0.20, 40.0), "cache_write_5m": 10.0, "cache_write_1h": 16.0,
                         "note": "models.md: $8/$40, reads $0.20, writes $10 (5 min) / $16 (1 h)"},
    "claude-opus-5": _row(5.0, 0.50, 25.0, "models.md: Opus 4.8 pricing $5/$25; read 0.1x (prompt-caching.md)"),
    "claude-opus-4-8": _row(5.0, 0.50, 25.0, "models.md: $5/$25; read 0.1x (prompt-caching.md)"),
    "claude-fable-5": _row(10.0, 1.0, 50.0, "models.md: Fable 5.1 per-token pricing $10/$50, cache reads $1"),
    "claude-fable-5-1": _row(10.0, 0.25, 50.0, "models.md: $10/$50, cache reads $0.25"),
    # Haiku 5.5 has two rate cards chosen by prompt length (input + cache write + cache read)
    "claude-haiku-5-5": _row(0.10, 0.01, 0.50, "models.md: $0.10/$0.50 for prompts <= 100K; reads 0.1x"),
    "claude-haiku-5-5@long": _row(0.50, 0.05, 2.50, "models.md: $0.50/$2.50 for prompts > 100K"),
}


def price_of(model: str, tok: dict) -> float | None:
    """API-equivalent dollars for one message's tokens; None for a model with no price."""
    p = PRICES.get(model)
    if p is None:
        return None
    if model == "claude-haiku-5-5" and tok["input"] + tok["cache_write_5m"] + tok["cache_write_1h"] + tok["cache_read"] > 100_000:
        p = PRICES["claude-haiku-5-5@long"]
    return sum(tok[k] * p[k] for k in KINDS) / 1e6


# ---------------------------------------------------------------- small helpers
TZ = ZoneInfo("Europe/Madrid")
SCHEMA = 6


def ts(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def iso(t: float | None) -> str | None:
    return None if t is None else dt.datetime.fromtimestamp(t, TZ).isoformat(timespec="seconds")


def norm_name(by: str | None) -> str:
    """Strip trailing ' for <user>' and normalize whitespace and case so both forms match one agent."""
    s = re.sub(r"\s+for\s+\S+\s*$", "", (by or "").strip())
    return re.sub(r"\s+", " ", s).lower()


def acct_id(email: str) -> str:
    return "acct-" + hashlib.sha1(email.encode()).hexdigest()[:8]    # never store the address itself


def transcripts_root() -> Path:
    return Path(os.environ.get("DIGA_TRANSCRIPTS", Path.home() / ".claude" / "projects"))


def cache_dir() -> Path:
    d = lib.home() / "cache" / "cost"
    d.mkdir(parents=True, exist_ok=True)
    return d


def calibration_path() -> Path:
    return lib.home() / "cost-calibration.jsonl"


def zero() -> dict:
    return {k: 0 for k in KINDS}


# ---------------------------------------------------------------- transcripts
RE_TS = re.compile(rb'"timestamp":"([^"]+)"')
RE_EMAIL = re.compile(rb"email address is (\S+?@\S+?)\.? Use")
RE_USAGE = re.compile(r"Current week \(all models\): (\d+)% used(?: \S+ resets ([^\n(]+?)\s*\(([^)]+)\))?")
RE_NOTE = re.compile(r"<task-id>(\w+)</task-id>.*?<subagent_tokens>(\d+)</subagent_tokens><tool_uses>(\d+)</tool_uses><duration_ms>(\d+)</duration_ms>", re.S)
RE_BY = re.compile(r"""DIGA_BY=["']([^"']+)["']""")
HARNESS_MARKS = (("harness next", "next"), ("harness improve", "improve"), ("project improve", "project_improve"), ("harness done", "done"),
                  ("harness refresh ", "next"))          # R51: claiming a refresh ends the start-up like `harness next`


def _line_ts(raw: bytes) -> float | None:
    m = RE_TS.search(raw)
    return ts(m.group(1).decode()) if m else None


def scan_file(path: Path) -> dict:
    """One transcript, streamed: its assistant messages (deduplicated by message id), the prompt,
    the agent name in it, /usage readings, logins and account changes, and task notifications."""
    msgs: dict[str, list] = {}
    tools: dict[str, set] = defaultdict(set)
    out = {"path": str(path), "prompt": None, "cwd": None, "session": None, "agent": None, "t_first": None,
           "usage_obs": [], "logins": [], "accounts": [], "notes": [], "marks": []}
    last_t, last_acct = None, None
    with open(path, "rb") as fh:
        for lineno, raw in enumerate(fh):
            is_asst = b'"type":"assistant"' in raw
            if is_asst:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if d.get("type") != "assistant":
                    continue
                m = d.get("message") or {}
                u = m.get("usage")
                t = ts(d.get("timestamp"))
                last_t = t or last_t
                mid = m.get("id") or d.get("requestId") or d.get("uuid")
                if u and mid:
                    cc = u.get("cache_creation") or {}
                    w1h = cc.get("ephemeral_1h_input_tokens") or 0
                    w5 = cc.get("ephemeral_5m_input_tokens")
                    if w5 is None:
                        w5 = (u.get("cache_creation_input_tokens") or 0) - w1h
                    msgs[mid] = [t, m.get("model"), u.get("input_tokens") or 0, w5, w1h,
                                 u.get("cache_read_input_tokens") or 0, u.get("output_tokens") or 0, 0]
                    # other iteration types (an advisor call, for one) are billed at the advisor's model
                    for it in u.get("iterations") or []:
                        if it.get("type") not in (None, "message"):
                            c = it.get("cache_creation") or {}
                            msgs[f"{mid}/{len(msgs)}"] = [t, d.get("advisorModel") or m.get("model"), it.get("input_tokens") or 0,
                                                         c.get("ephemeral_5m_input_tokens") or 0, c.get("ephemeral_1h_input_tokens") or 0,
                                                         it.get("cache_read_input_tokens") or 0, it.get("output_tokens") or 0, 0]
                for b in m.get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        tools[mid].add(b.get("id"))
                        cmd = json.dumps(b.get("input") or {})
                        for needle, kind in HARNESS_MARKS:
                            if needle in cmd and t:
                                out["marks"].append([t, kind])
                if out["session"] is None:
                    out["session"], out["agent"] = d.get("sessionId"), d.get("agentId")
                continue
            if out["prompt"] is None and b'"type":"user"' in raw[:400]:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                c = (d.get("message") or {}).get("content")
                if d.get("type") == "user" and isinstance(c, str):
                    out.update(prompt=c[:6000], cwd=d.get("cwd"), session=d.get("sessionId"), agent=d.get("agentId"),
                               t_first=ts(d.get("timestamp")))
            if b"Current week (all models)" in raw and b'"type":"system"' in raw[:300] and b"local-command-stdout" in raw:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                mm = RE_USAGE.search(d.get("content") or "")
                if mm:
                    out["usage_obs"].append([ts(d.get("timestamp")), int(mm.group(1)), (mm.group(2) or "").strip(), mm.group(3)])
            if b"<command-name>/login</command-name>" in raw and (b'"type":"system"' in raw[:300] or b'"type":"user"' in raw[:400]):
                t = _line_ts(raw)
                if t and t not in [x[0] for x in out["logins"]]:
                    out["logins"].append([t, lineno])
            # the account's address as Claude Code's own context gives it (not a tool result quoting one)
            if b"email address is" in raw and b"# userEmail" in raw and b'"tool_result"' not in raw:
                for em in RE_EMAIL.finditer(raw):
                    a = acct_id(em.group(1).decode(errors="replace"))
                    if a != last_acct:
                        out["accounts"].append([_line_ts(raw) or last_t, a, lineno])
                        last_acct = a
            if b"<task-notification>" in raw and b"<subagent_tokens>" in raw and b'"type":"user"' in raw[:400]:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                c = (d.get("message") or {}).get("content")
                c = c if isinstance(c, str) else json.dumps(c)
                for nm in RE_NOTE.finditer(c):
                    out["notes"].append([ts(d.get("timestamp")), nm.group(1), int(nm.group(2)), int(nm.group(3)), int(nm.group(4))])
    for mid, r in msgs.items():
        r[7] = len(tools.get(mid, ()))
    out["msgs"] = [[mid, *r] for mid, r in msgs.items() if r[0] is not None]
    meta = Path(str(path).removesuffix(".jsonl") + ".meta.json")
    out["meta"] = json.loads(meta.read_text(encoding="utf-8")) if meta.exists() else None
    out["is_sub"] = "/subagents/" in str(path)
    if out["session"] is None and not out["is_sub"]:
        out["session"] = path.stem
    return out


def transcript_files(root: Path, since: float | None) -> list[Path]:
    fs = [Path(p) for p in glob.glob(str(root / "*" / "*.jsonl")) + glob.glob(str(root / "*" / "*" / "subagents" / "*.jsonl"))]
    return sorted((f for f in fs if since is None or f.stat().st_mtime >= since), key=lambda f: f.stat().st_mtime)


def scan(since: float | None = None, say=lambda *a: None) -> list[dict]:
    """Every transcript changed since `since`, parsed or taken from the cache (keyed by size and mtime)."""
    root, cd = transcripts_root(), cache_dir() / "transcripts"
    cd.mkdir(exist_ok=True)
    out, parsed = [], 0
    for f in transcript_files(root, since):
        st = f.stat()
        key = hashlib.sha1(str(f).encode()).hexdigest()[:16]
        cp = cd / f"{key}.json"
        rec = None
        if cp.exists():
            try:
                rec = json.loads(cp.read_text(encoding="utf-8"))
                if rec.get("_sig") != [st.st_size, st.st_mtime, SCHEMA]:
                    rec = None
            except ValueError:
                rec = None
        if rec is None:
            rec = scan_file(f)
            rec["_sig"] = [st.st_size, st.st_mtime, SCHEMA]
            tmp = cp.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(rec), encoding="utf-8")
            tmp.replace(cp)
            parsed += 1
        out.append(rec)
    say(f"{len(out)} transcripts ({parsed} parsed, {len(out) - parsed} from the cache) under {root}")
    return out


# ---------------------------------------------------------------- accounts and calibration
def account_timeline(recs: list[dict]) -> list[tuple[float, str]]:
    """When each account became the active login. A /login is followed, in the same transcript, by the
    new account's address; a session's first mention is its account at start. Logins are machine-wide."""
    pts = []
    for r in recs:
        acc = sorted(r["accounts"], key=lambda a: a[2])     # in file order: a mention's own time may be missing or stale
        if acc and (acc[0][0] or r["t_first"]):
            pts.append((r["t_first"] or acc[0][0], acc[0][1]))
        for t, line in r["logins"]:
            nxt = next((a for a in acc if a[2] > line), None)
            if nxt:
                pts.append((t, nxt[1]))
    pts.sort()
    tl = []
    for t, a in pts:
        if not tl or tl[-1][1] != a:
            tl.append((t, a))
    return tl


def account_at(tl, t) -> str | None:
    a = None
    for t0, acc in tl:
        if t0 <= t:
            a = acc
        else:
            break
    return a or (tl[0][1] if tl else None)


def observations(recs, tl) -> list[dict]:
    obs = []
    for r in recs:
        for t, pct, resets, tz in r["usage_obs"]:
            obs.append({"at": t, "percent": pct, "account": account_at(tl, t), "resets": resets, "source": "transcript /usage"})
    p = calibration_path()
    for o in (lib.read_jsonl(p) if p.exists() else []):
        if o.get("percent") is None:
            continue
        t = ts(o["at"])
        obs.append({"at": t, "percent": o["percent"], "account": o.get("account") or account_at(tl, t),
                    "resets": o.get("resets", ""), "source": f"calibrate ({o.get('by', '?')})", "note": o.get("note")})
    obs.sort(key=lambda o: o["at"])
    keep = []
    oldest = (obs[-1]["at"] if obs else 0) - CALIBRATION_DAYS * 86400
    obs = [o for o in obs if o["at"] >= oldest]     # limits and plans change: only recent readings
    for o in obs:     # the same reading seen twice (the same percent within an hour) counts once
        if any(k["account"] == o["account"] and k["percent"] == o["percent"] and abs(k["at"] - o["at"]) < 3600 for k in keep):
            continue
        keep.append(o)
    return keep


# Published outside estimates of a weekly limit in API-equivalent dollars, used for an account with no
# readings of its own once its plan is known (`calibrate --account A --plan P`). None is from Anthropic.
#  - botfarm-site.pages.dev/blog/claude-max-true-price (Feb-Mar 2026, 95% Opus 4.6 at $5/$25):
#    Max 5x $5.44 per 1% (~$523/week), Max 20x $10.99 per 1% (~$1,100/week).
#  - dev.classmethod.jp/articles/claude-max-20x-weekly-limit-not-4x (Aug 2026, during the +50% weekly
#    promotion of May 13-Aug 31): Max 5x ~$1,000-1,200, Max 20x ~$3,400-3,900; /1.5 for the normal limit:
#    Max 5x ~$670-800, Max 20x ~$2,270-2,600. Says Fable used about twice the limit per dollar of Opus.
#  - support.claude.com (Team plan): a Premium seat has 6.25x Pro per session (Max 5x: 5x); the weekly
#    limit is not stated as a multiple. Prior: Max 5x x 1.25, wide.
PLAN_PRIORS = {
    "max5": {"usd_per_week": (523, 800), "source": "botfarm Feb 2026; classmethod Aug 2026 / 1.5"},
    "max20": {"usd_per_week": (1100, 2600), "source": "botfarm Feb 2026; classmethod Aug 2026 / 1.5"},
    "team-premium": {"usd_per_week": (650, 1000), "source": "Max 5x range x 1.25 (support.claude.com: 6.25x Pro per session); weekly not published"},
    "team-standard": {"usd_per_week": (100, 250), "source": "Pro-like (1.25x Pro per session); weekly not published; guess"},
}


def account_plans() -> dict:
    p = calibration_path()
    return {o["account"]: o["plan"] for o in (lib.read_jsonl(p) if p.exists() else []) if o.get("plan") and o.get("account")}


CALIBRATION_DAYS = int(os.environ.get("DIGA_COST_CALIBRATION_DAYS", 14))


def cost_between(msgs, tl, acct, t0, t1) -> float:
    return sum(m["usd"] for m in msgs if t0 < m["t"] <= t1 and (acct is None or m["account"] == acct))


def calibrate_rates(obs, msgs, tl) -> dict:
    """Dollars (API-equivalent) per 1% of each account's weekly limit, from consecutive readings of the
    same account in the same week. The readings are whole percents, so each difference is +-1."""
    out = {}
    by_acct = defaultdict(list)
    for o in obs:
        by_acct[o["account"]].append(o)
    for acct, pts in by_acct.items():
        pts.sort(key=lambda o: o["at"])
        spans, cur = [], [pts[0]]
        for o in pts[1:]:
            if o["percent"] < cur[-1]["percent"]:     # the week reset between them
                spans.append(cur)
                cur = [o]
            else:
                cur.append(o)
        spans.append(cur)
        intervals, total_usd, total_pct = [], 0.0, 0
        for sp in spans:
            for a, b in zip(sp, sp[1:]):
                d = b["percent"] - a["percent"]
                usd = cost_between(msgs, tl, acct, a["at"], b["at"])
                intervals.append({"from": iso(a["at"]), "to": iso(b["at"]), "pct": d, "usd": round(usd, 2),
                                  "usd_per_pct": round(usd / d, 2) if d > 0 else None})
                total_usd += usd
                total_pct += d
        rec = {"account": acct, "points": len(pts), "intervals": intervals,
               "readings": [{"at": iso(o["at"]), "percent": o["percent"], "source": o["source"]} for o in pts]}
        if total_pct > 0 and total_usd > 0:
            n_int = sum(1 for i in intervals if i["pct"] > 0)
            rec.update(usd_per_pct=total_usd / total_pct,
                       lo=total_usd / (total_pct + n_int), hi=total_usd / max(total_pct - n_int, 0.5),
                       spread=[min(i["usd_per_pct"] for i in intervals if i["usd_per_pct"]),
                               max(i["usd_per_pct"] for i in intervals if i["usd_per_pct"])])
        out[acct] = rec
    return out


def share(usd_by_acct: dict, rates: dict) -> dict | None:
    """Share of the weekly limit, in percent, with the range from the readings' rounding."""
    if not any(usd_by_acct.values()):
        return {"pct": 0.0, "lo": 0.0, "hi": 0.0, "points": 0}
    known = [r for r in rates.values() if r.get("usd_per_pct")]
    plans = account_plans()
    if not known and not any(plans.get(a) in PLAN_PRIORS for a in usd_by_acct):
        return None
    pct = lo = hi = 0.0
    pts, borrowed = 0, False
    for a, usd in usd_by_acct.items():
        r = rates.get(a) if rates.get(a, {}).get("usd_per_pct") else None
        plan = plans.get(a)
        if r is None and plan in PLAN_PRIORS:     # no readings of its own: the published range for its plan
            lo_w, hi_w = PLAN_PRIORS[plan]["usd_per_week"]
            r = {"usd_per_pct": (lo_w * hi_w) ** 0.5 / 100, "lo": lo_w / 100, "hi": hi_w / 100, "points": 0}
            borrowed = True
        if r is None and not known:
            return None
        if r is None:    # an account with no readings and no plan: assume the same plan as the calibrated ones
            borrowed = True
            r = {"usd_per_pct": statistics.mean(k["usd_per_pct"] for k in known), "lo": min(k["lo"] for k in known),
                 "hi": max(k["hi"] for k in known), "points": max(k["points"] for k in known)}
        pct += usd / r["usd_per_pct"]
        lo += usd / r["hi"]
        hi += usd / r["lo"]
        pts = max(pts, r["points"])
    return {"pct": round(pct, 3), "lo": round(lo, 3), "hi": round(hi, 3), "points": pts, "borrowed": borrowed}


# ---------------------------------------------------------------- runs
def build(since: float | None = None, say=lambda *a: None) -> dict:
    """All runs with their priced messages, the account timeline and the calibration."""
    recs = scan(since, say)
    tl = account_timeline(recs)
    seen, runs, allmsgs = set(), [], []
    diga_sessions = set()
    for r in recs:
        if r["is_sub"] and _is_diga(r):
            diga_sessions.add(r["session"])
    notes = {}
    for r in recs:
        for t, tid, tok, tu, ms in r["notes"]:
            notes[tid] = {"subagent_tokens": tok, "tool_uses": tu, "duration_ms": ms}
    for r in recs:
        msgs = []
        for mid, t, model, i, w5, w1h, cr, o, ntool in sorted(r["msgs"], key=lambda m: m[1]):
            if mid in seen:     # a resumed session copies earlier messages
                continue
            seen.add(mid)
            tok = {"input": i, "cache_write_5m": w5, "cache_write_1h": w1h, "cache_read": cr, "output": o}
            usd = price_of(model, tok)
            m = {"t": t, "model": model, "tok": tok, "usd": usd or 0.0, "priced": usd is not None or model == "<synthetic>",
                 "tools": ntool, "account": account_at(tl, t)}
            msgs.append(m)
        if not msgs:
            continue
        allmsgs.extend(msgs)
        name = None
        if r["prompt"]:
            mm = RE_BY.search(r["prompt"])
            name = mm.group(1) if mm else None
        is_diga_run = _is_diga(r) or (not r["is_sub"] and r["session"] in diga_sessions)
        rid = r["agent"] or r["session"] or Path(r["path"]).stem
        t0 = min([m["t"] for m in msgs] + ([r["t_first"]] if r["t_first"] else []))
        t1 = max(m["t"] for m in msgs)
        runs.append({"id": rid, "session": r["session"], "sub": r["is_sub"], "diga": is_diga_run,
                     "name": name, "key": norm_name(name) if name else None,
                     "desc": (r["meta"] or {}).get("description") or ("main session" if not r["is_sub"] else None),
                     "t0": t0, "t1": t1, "msgs": msgs, "marks": sorted(r["marks"]), "note": notes.get(r["agent"]),
                     "prompt": r["prompt"] or "", "path": r["path"]})
    obs = observations(recs, tl)
    rates = calibrate_rates(obs, allmsgs, tl)
    return {"runs": runs, "timeline": tl, "obs": obs, "rates": rates, "msgs": allmsgs}


def _is_diga(r) -> bool:
    return bool((r["cwd"] or "").startswith(str(lib.home().parent)) or (r["prompt"] and str(lib.home().parent) in r["prompt"]))


def tally(msgs) -> dict:
    tok, models, usd, tools, acct, unpriced = zero(), Counter(), 0.0, 0, Counter(), Counter()
    for m in msgs:
        for k in KINDS:
            tok[k] += m["tok"][k]
        models[m["model"]] += 1
        usd += m["usd"]
        tools += m["tools"]
        acct[m["account"]] += m["usd"]
        if not m["priced"]:
            unpriced[m["model"]] += 1
    return {"tokens": tok, "models": dict(models), "usd": usd, "tool_calls": tools, "messages": len(msgs),
            "usd_by_account": dict(acct), "unpriced": dict(unpriced)}


def active_seconds(times, gap=600) -> float:
    """Wall time while working: gaps over 10 minutes between messages (waiting on a background job,
    resumed later) are left out."""
    times = sorted(times)
    return sum(min(b - a, gap) for a, b in zip(times, times[1:]))


# ---------------------------------------------------------------- harness, readings, local time
def books() -> list[str]:
    return sorted(p.parent.name for p in (lib.home() / "sources").glob("*/harness-log.jsonl"))


def harness_units(slug) -> dict:
    p = lib.home() / "sources" / slug / "harness.toml"
    try:
        h = tomllib.loads(p.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    return {u["id"]: u for u in h.get("unit", [])}


def harness_events() -> list[dict]:
    ev = []
    for slug in books():
        for e in lib.read_jsonl(lib.home() / "sources" / slug / "harness-log.jsonl"):
            ev.append({**e, "book": slug, "t": ts(e.get("at")), "key": norm_name(e.get("by"))})
    pl = lib.home() / "project-log.jsonl"
    for e in (lib.read_jsonl(pl) if pl.exists() else []):
        ev.append({**e, "book": None, "t": ts(e.get("at")), "key": norm_name(e.get("by"))})
    return sorted((e for e in ev if e["t"]), key=lambda e: e["t"])


def _cached_json(files, name, extract):
    """extract(path) for each file, cached by mtime in cache/cost/<name>.json."""
    cp = cache_dir() / f"{name}.json"
    try:
        old = json.loads(cp.read_text(encoding="utf-8")) if cp.exists() else {}
    except ValueError:
        old = {}
    new, out = {}, []
    for f in files:
        mt = os.path.getmtime(f)
        hit = old.get(f)
        if hit and hit[0] == mt:
            new[f] = hit
        else:
            try:
                new[f] = [mt, extract(f.replace("\\", "/"))]
            except (ValueError, OSError):
                new[f] = [mt, None]
        if new[f][1] is not None:
            out.extend(new[f][1] if isinstance(new[f][1], list) else [new[f][1]])
    cp.write_text(json.dumps(new), encoding="utf-8")
    return out


def _models(v: dict) -> str:
    got = v.get("models") or {}
    return (" by " + ", ".join(f"{m} x{n}" for m, n in sorted(got.items(), key=lambda x: -x[1]))) if got else ""


def is_local_model_reader(reader: str | None) -> bool:
    """Whether `reader` is one of dig-a's local neural models (GPU seconds, $0.00 remote API cost)."""
    r = str(reader or "").strip().lower()
    return readers.is_custom(r) or r.startswith(("diga-suite:", "diga-vlm:"))


def _local_reading_sec(method: dict) -> float:
    """GPU/wall seconds recorded by a local neural model reading (`method.timings.total_s` when present)."""
    timings = method.get("timings")
    if isinstance(timings, dict):
        total = timings.get("total_s")
        if isinstance(total, (int, float)) and not isinstance(total, bool):
            return max(0.0, float(total))
        parts = [float(v) for k, v in timings.items()
                 if k.endswith("_s") and isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0]
        if parts:
            return sum(parts)
    sec = method.get("sec")
    if isinstance(sec, (int, float)) and not isinstance(sec, bool):
        return max(0.0, float(sec))
    return 0.0


def _page_from_reading_path(f: str) -> int | None:
    if "/pages/" not in f:
        return None
    seg = f.split("/pages/", 1)[1].split("/", 1)[0]
    m = re.search(r"(\d+)$", seg)
    return int(m.group(1)) if m else None


def _is_gpu_local_kind(kind: str) -> bool:
    return kind in ("layout", "pin") or "gpu" in kind


def _local_models_summary(u: dict) -> str:
    loc_m = u.get("local_models") or {}
    if not loc_m:
        return ""
    gpu = sum(v for k, v in (u.get("local_sec") or {}).items() if _is_gpu_local_kind(k))
    return f"; local {sum(loc_m.values())} calls ({gpu:.0f}s)" + _models({"models": loc_m})


def vlm_readings() -> list[dict]:
    def ex(f):
        d = json.loads(Path(f).read_text(encoding="utf-8"))
        m = d.get("method") or {}
        reader = str(m.get("reader") or "").strip().lower()
        if reader != "vlm" and not reader.startswith("vlm:"):
            return None
        u = m.get("usage") or {}
        return {"book": f.split("/sources/")[1].split("/")[0], "t": ts(d.get("made")), "key": norm_name(d.get("by")),
                "pages": d.get("pdf_pages") or [], "in": u.get("input_tokens") or 0, "out": u.get("output_tokens") or 0,
                "has_usage": bool(u), "model": readers.model_of(m)}
    fs = glob.glob(str(lib.home() / "sources" / "*" / "pages" / "*" / "*" / "readings" / "*.json"))
    rs = _cached_json(fs, "readings-by-model", ex)

    def skims(f):
        book = f.split("/sources/")[1].split("/")[0]
        return [{"book": book, "t": ts(s.get("at")), "key": None, "pages": [s.get("pdf_page")], "in": 0, "out": 0,
                 "has_usage": False, "skim": True} for s in lib.read_jsonl(Path(f))]
    rs += _cached_json(glob.glob(str(lib.home() / "sources" / "*" / "skims.jsonl")), "skims", skims)
    def asks(f):               # questions put to the vision model (dig-a see): spent, nothing stored in the book
        book = f.split("/sources/")[1].split("/")[0]
        return [{"book": book, "t": ts(s.get("at")), "key": norm_name(s.get("by")), "pages": [s.get("pdf_page")],
                 "in": (s.get("usage") or {}).get("input_tokens") or 0, "out": (s.get("usage") or {}).get("output_tokens") or 0,
                 "has_usage": bool(s.get("usage")), "ask": True} for s in lib.read_jsonl(Path(f))]
    rs += _cached_json(glob.glob(str(lib.home() / "sources" / "*" / "asks.jsonl")), "asks", asks)
    return [r for r in rs if r["t"]]


def local_seconds() -> list[dict]:
    """GPU/CPU seconds recorded by the word, layout, pin caches and local neural model readings."""
    def words(f):
        book, page = f.split("/cache/")[1].split("/")[0], int(re.search(r"p(\d+)\.json$", f).group(1))
        d = json.loads(Path(f).read_text(encoding="utf-8"))
        return [{"book": book, "page": page, "t": ts(e.get("at")), "sec": e.get("sec") or 0,
                 "kind": f"ocr_{e.get('device') or 'cpu'}"} for e in (d.get("engines") or {}).values() if isinstance(e, dict)]

    def layout(f):
        book, page = f.split("/cache/")[1].split("/")[0], int(re.search(r"p(\d+)\.json$", f).group(1))
        d = json.loads(Path(f).read_text(encoding="utf-8"))
        return {"book": book, "page": page, "t": ts(d.get("at")), "sec": d.get("sec") or 0, "kind": "layout"}

    def pin(f):
        book, page = f.split("/sources/")[1].split("/")[0], int(f.split("/pages/")[1].split("/")[0])
        d = json.loads(Path(f).read_text(encoding="utf-8"))
        look = d.get("look") or {}
        return {"book": book, "page": page, "t": ts(d.get("at")), "sec": (look.get("sec") or 0), "kind": "pin"}

    def local_models(f):
        d = json.loads(Path(f).read_text(encoding="utf-8"))
        m = d.get("method") or {}
        reader = str(m.get("reader") or "").strip()
        if not is_local_model_reader(reader):
            return None
        book = f.split("/sources/")[1].split("/")[0]
        pages = [int(p) for p in (d.get("pdf_pages") or [])
                 if (isinstance(p, int) and not isinstance(p, bool)) or (isinstance(p, str) and p.isdigit())]
        page = pages[0] if pages else _page_from_reading_path(f)
        if not pages and page is not None:
            pages = [page]
        return {"book": book, "page": page, "pages": pages, "key": norm_name(d.get("by")),
                "t": ts(d.get("made")), "sec": _local_reading_sec(m),
                "kind": f"{reader.lower()}_gpu", "reader": reader,
                "local_model": readers.model_of(m) or reader}
    h = lib.home()
    out = _cached_json(glob.glob(str(h / "cache" / "*" / "words" / "*.json")), "words", words)
    out += _cached_json(glob.glob(str(h / "cache" / "*" / "layout" / "*.json")), "layout", layout)
    out += _cached_json(glob.glob(str(h / "sources" / "*" / "pages" / "*" / "*" / "pin.json")), "pin", pin)
    out += _cached_json(glob.glob(str(h / "sources" / "*" / "pages" / "*" / "*" / "readings" / "*.json")),
                        "local-model-readings", local_models)
    return [r for r in out if r["t"]]


# ---------------------------------------------------------------- attribution
def attribute(B: dict) -> dict:
    """Split each run's messages into unit windows (claimed -> done/released/next claim) and overhead:
    start-up (before the first `harness next`), book step (from the last unit's end to an `improved`
    record by the same agent), project step (likewise for `project_improved`) and between (the rest)."""
    ev = harness_events()
    by_key = defaultdict(list)
    for e in ev:
        by_key[e["key"]].append(e)
    units = {}          # (book, unit) -> record
    unit_defs = {b: harness_units(b) for b in books()}
    for run in B["runs"]:
        run["units"], run["buckets"] = [], defaultdict(list)
        if not run["diga"]:
            run["kind"] = "other project"
            continue
        if not run["sub"]:
            run["kind"] = "coordinator"
            run["buckets"]["coordinator"] = run["msgs"]
            continue
        mine = [e for e in by_key.get(run["key"], []) if run["key"] and run["t0"] - 600 <= e["t"] <= run["t1"] + 600]
        wins = []
        for i, e in enumerate(mine):
            if e["event"] not in ("claimed", "refresh_claimed"):
                continue
            refresh = e["event"] == "refresh_claimed"       # R51: a refresh of an accepted unit is its own window, kind "refresh"
            ends = ("refreshed", "refresh_released") if refresh else ("done", "released")
            end, how = run["t1"], "run ended"
            for f in mine[i + 1:]:
                if f["event"] in ends and f.get("unit") == e["unit"] and f["book"] == e["book"]:
                    end, how = f["t"], f["event"]
                    break
                if f["event"] in ("claimed", "refresh_claimed"):
                    end, how = f["t"], "next claim"
                    break
            wins.append({"book": e["book"], "unit": e["unit"], "t0": e["t"], "t1": end, "end": how, "msgs": [],
                         **({"kind": "refresh"} if refresh else {})})
        steps = []
        for e in mine:
            if e["event"] in ("improved", "project_improved"):
                before = [w["t1"] for w in wins if w["t1"] <= e["t"]]
                nexts = [t for t, k in run["marks"] if k == "next"]
                start = max(before) if before else (nexts[0] if nexts else run["t0"])
                steps.append((start, e["t"], "book_step" if e["event"] == "improved" else "project_step", e.get("book")))
        if wins:
            run["kind"] = "plan" if all(w["unit"] == "plan" for w in wins) else "units"
        elif any(s[2] == "project_step" for s in steps) or "project step" in f"{run['name']} {run['desc']}".lower():
            run["kind"] = "project step"
        elif any(s[2] == "book_step" for s in steps) or " wave" in (run["name"] or ""):
            run["kind"] = "units"         # a unit agent that only did a book step, or got no unit
        else:
            run["kind"] = "fix/tool/trial"
        first_next = min([t for t, k in run["marks"] if k == "next"] + [w["t0"] for w in wins] + [run["t1"] + 1])
        for m in run["msgs"]:
            hit = [w for w in wins if w["t0"] <= m["t"] <= w["t1"]]
            if hit:
                for w in hit:
                    w["msgs"].append({**m, "usd": m["usd"] / len(hit), "tok": {k: v / len(hit) for k, v in m["tok"].items()}})
                continue
            st = next((s for s in steps if s[0] <= m["t"] <= s[1]), None)
            if st:
                run["buckets"][st[2]].append(m)
            elif m["t"] <= first_next:
                run["buckets"]["startup"].append(m)
            else:
                run["buckets"]["between"].append(m)
        run["units"] = wins
        run["steps"] = steps
        if not wins and run["kind"] in ("project step", "fix/tool/trial"):     # all of it is that kind of work
            run["buckets"] = defaultdict(list, {run["kind"]: run["msgs"]})
        slugs = {s for s in books() if s in (run["prompt"] or "")} | {w["book"] for w in wins} | {s[3] for s in steps if s[3]}
        run["books"] = sorted(slugs)
        # the run's overhead is shared by its units in proportion to their wall time
        over = {k: sum(m["usd"] for m in v) for k, v in run["buckets"].items()}
        over_acct = defaultdict(float)
        for v in run["buckets"].values():
            for m in v:
                over_acct[m["account"]] += m["usd"]
        wall = sum(w["t1"] - w["t0"] for w in wins) or 1
        for w in wins:
            f = (w["t1"] - w["t0"]) / wall
            w["overhead"] = {k: v * f for k, v in over.items()}
            w["overhead_by_account"] = {k: v * f for k, v in over_acct.items()}
            w["run"], w["by"], w["run_kind"] = run["id"], run["name"], run["kind"]
            u = units.setdefault((w["book"], w["unit"], w.get("kind")), {"book": w["book"], "unit": w["unit"], "attempts": [],
                                                                        **({"kind": w["kind"]} if w.get("kind") else {})})
            u["attempts"].append(w)
    # vision-model readings and local seconds go to the unit whose window and pages hold them
    vlm, loc = vlm_readings(), local_seconds()
    unit_list = list(units.values())
    for u in unit_list:
        d = unit_defs.get(u["book"], {}).get(u["unit"], {})
        u["pages"] = d.get("pages") or []
        u["vlm"] = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "skims": 0, "without_usage": 0, "models": {}}
        u["local_sec"] = Counter()
        u["local_models"] = Counter()
    claimed_r, claimed_l = set(), set()
    for u in unit_list:
        pages = set(u["pages"])
        for w in u["attempts"]:
            key = norm_name(w["by"])
            for i, r in enumerate(vlm):
                if i in claimed_r or r["book"] != u["book"] or not (w["t0"] <= r["t"] <= w["t1"]):
                    continue
                if r["key"] == key or (pages & set(r["pages"])):
                    claimed_r.add(i)
                    if r.get("skim"):
                        u["vlm"]["skims"] += 1
                        continue
                    u["vlm"]["calls"] += 1
                    u["vlm"]["input_tokens"] += r["in"]
                    u["vlm"]["output_tokens"] += r["out"]
                    u["vlm"]["without_usage"] += 0 if r["has_usage"] else 1
                    if r.get("model"):
                        u["vlm"]["models"][r["model"]] = u["vlm"]["models"].get(r["model"], 0) + 1
            for i, r in enumerate(loc):
                if i in claimed_l or r["book"] != u["book"] or not (w["t0"] <= r["t"] <= w["t1"]):
                    continue
                r_pages = r.get("pages")
                page_hit = bool(pages & set(r_pages)) if r_pages else (r.get("page") in pages)
                if page_hit or (bool(key) and r.get("key") == key):
                    claimed_l.add(i)
                    u["local_sec"][r["kind"]] += r["sec"]
                    if r.get("local_model"):
                        u["local_models"][r["local_model"]] += 1
    left_vlm = defaultdict(lambda: {"calls": 0, "input_tokens": 0, "output_tokens": 0, "skims": 0})
    for i, r in enumerate(vlm):
        if i not in claimed_r:
            b = left_vlm[r["book"]]
            if r.get("skim"):
                b["skims"] += 1
            else:
                b["calls"] += 1
                b["input_tokens"] += r["in"]
                b["output_tokens"] += r["out"]
    left_loc = defaultdict(Counter)
    for i, r in enumerate(loc):
        if i not in claimed_l:
            left_loc[r["book"]][r["kind"]] += r["sec"]
    for u in unit_list:
        _summarise_unit(u, B["rates"])
    return {"units": unit_list, "vlm_unattributed": dict(left_vlm), "local_unattributed": {k: dict(v) for k, v in left_loc.items()}}


def _summarise_unit(u, rates):
    msgs = [m for w in u["attempts"] for m in w["msgs"]]
    t = tally(msgs)
    over = Counter()
    acct = Counter(t["usd_by_account"])
    for w in u["attempts"]:
        over.update(w["overhead"])
        acct.update(w["overhead_by_account"])
    done = [w for w in u["attempts"] if w["end"] in ("done", "refreshed")]
    u.update(status=done[-1]["end"] if done else (u["attempts"][-1]["end"]), wall_s=sum(w["t1"] - w["t0"] for w in u["attempts"]),
             tokens=t["tokens"], models=t["models"], tool_calls=t["tool_calls"], usd=t["usd"],
             overhead_usd=dict(over), total_usd=t["usd"] + sum(over.values()),
             subscription=share(dict(acct), rates), local_sec=dict(u["local_sec"]),
             local_models=dict(u.get("local_models") or {}))


def unit_row(u) -> dict:
    return {"book": u["book"], "unit": u["unit"], **({"kind": u["kind"]} if u.get("kind") else {}), "pages": u["pages"], "status": u["status"],
            "attempts": [{"run": w["run"], "by": w["by"], "claimed": iso(w["t0"]), "ended": iso(w["t1"]), "end": w["end"],
                          "usd": round(sum(m["usd"] for m in w["msgs"]), 4)} for w in u["attempts"]],
            "wall_s": round(u["wall_s"]), "tokens": {k: round(v) for k, v in u["tokens"].items()}, "models": u["models"],
            "tool_calls": u["tool_calls"], "usd": round(u["usd"], 4),
            "overhead_usd": {k: round(v, 4) for k, v in u["overhead_usd"].items()}, "total_usd": round(u["total_usd"], 4),
            "subscription_pct": u["subscription"], "vlm": u["vlm"], "local_sec": {k: round(v, 1) for k, v in u["local_sec"].items()},
            **({"local_models": u["local_models"]} if u.get("local_models") else {}),
            "prices": PRICE_DATE}


def write_costs(units, slug=None):
    rows = defaultdict(list)
    for u in units:
        rows[u["book"]].append(unit_row(u))
    for b, rs in rows.items():
        if slug and b != slug:
            continue
        p = lib.home() / "sources" / b / "costs.jsonl"
        new = {(r["unit"], r.get("kind")) for r in rs}
        rs = rs + [r for r in (lib.read_jsonl(p) if p.exists() else []) if (r["unit"], r.get("kind")) not in new]   # older units stay
        tmp = p.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in sorted(rs, key=lambda r: r["attempts"][0]["claimed"])), encoding="utf-8")
        tmp.replace(p)


def run_row(run, rates) -> dict:
    t = tally(run["msgs"])
    times = [m["t"] for m in run["msgs"]]
    return {"id": run["id"], "kind": run.get("kind"), "name": run["name"], "desc": run["desc"], "start": iso(run["t0"]),
            "end": iso(run["t1"]), "wall_s": round(run["t1"] - run["t0"]), "active_s": round(active_seconds(times)),
            "models": t["models"], "tokens": t["tokens"], "tool_calls": t["tool_calls"], "messages": t["messages"],
            "usd": round(t["usd"], 4), "subscription_pct": share(t["usd_by_account"], rates),
            "units": [f"{w['book']}/{w['unit']}" + ("" if w["end"] == "done" else f" ({w['end']})") for w in run.get("units", [])],
            "overhead_usd": {k: round(sum(m["usd"] for m in v), 4) for k, v in run.get("buckets", {}).items()},
            "books": run.get("books", []), "notification": run.get("note"), "unpriced": t["unpriced"],
            "final_context": _final_context(run["msgs"])}


def _final_context(msgs):
    if not msgs:
        return 0
    m = max(msgs, key=lambda m: m["t"])
    return sum(m["tok"].values())


# ---------------------------------------------------------------- reports
def window(a) -> tuple[float | None, float | None]:
    if getattr(a, "today", False) or getattr(a, "cmd", None) == "today" and not (a.since or a.until):
        d0 = dt.datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
        return d0.timestamp(), None
    s = ts(_date(a.since)) if getattr(a, "since", None) else None
    u = ts(_date(a.until, end=True)) if getattr(a, "until", None) else None
    return s, u


def _date(s, end=False):
    if len(s) == 10:
        d = dt.datetime.fromisoformat(s).replace(tzinfo=TZ)
        return (d + dt.timedelta(days=1) if end else d).isoformat()
    d = dt.datetime.fromisoformat(s)
    return (d if d.tzinfo else d.replace(tzinfo=TZ)).isoformat()


def in_window(t, w):
    return (w[0] is None or t >= w[0]) and (w[1] is None or t < w[1])


def money(x):
    return f"${x:,.2f}"


def pct(s):
    if not s:
        return "n/a"
    return f"{s['pct']:.2f}% ({s['lo']:.2f}-{s['hi']:.2f})"


def _load(a, say):
    since = None
    w = window(a)
    if w[0]:
        since = w[0] - 3 * 86400
    if getattr(a, "days", None):
        since = dt.datetime.now().timestamp() - a.days * 86400
    B = build(since if since else dt.datetime.now().timestamp() - 14 * 86400, say)
    return B, w


def summary(B, A, w) -> dict:
    """Totals for the window: by kind of run, the coordinator's share, units by book (median, spread)."""
    runs = [r for r in B["runs"] if r["diga"]]
    by_kind = defaultdict(lambda: {"usd": 0.0, "runs": 0, "models": Counter(), "tokens": zero()})
    split = Counter()
    for r in runs:
        ms = [m for m in r["msgs"] if in_window(m["t"], w)]
        if not ms:
            continue
        k = by_kind[r["kind"]]
        t = tally(ms)
        k["usd"] += t["usd"]
        k["runs"] += 1
        k["models"].update(t["models"])
        for kk in KINDS:
            k["tokens"][kk] += t["tokens"][kk]
        for w_ in r.get("units", []):
            split["unit work"] += sum(m["usd"] for m in w_["msgs"] if in_window(m["t"], w))
        for b, v in r.get("buckets", {}).items():
            split[b] += sum(m["usd"] for m in v if in_window(m["t"], w))
    total = sum(v["usd"] for v in by_kind.values())
    all_usd = sum(m["usd"] for m in B["msgs"] if in_window(m["t"], w))
    books_ = defaultdict(list)
    for u in A["units"]:
        if u["status"] == "done" and any(in_window(x["t1"], w) for x in u["attempts"] if x["end"] == "done"):
            books_[u["book"]].append(u)
    per_book = {}
    for b, us in sorted(books_.items()):
        tot = [u["total_usd"] for u in us]
        q = statistics.quantiles(tot, n=4) if len(tot) >= 4 else [min(tot), statistics.median(tot), max(tot)]
        per_book[b] = {"done_units": len(us), "median_usd": statistics.median(tot), "q1": q[0], "q3": q[-1],
                       "min": min(tot), "max": max(tot), "sum_usd": sum(tot),
                       "direct_share": sum(u["usd"] for u in us) / (sum(tot) or 1),
                       "vlm_calls_median": statistics.median([u["vlm"]["calls"] for u in us]),
                       "vlm_calls_sum": sum(u["vlm"]["calls"] for u in us),
                       "pages": sum(len(u["pages"]) for u in us),
                       "subscription_pct_median": statistics.median([(u["subscription"] or {}).get("pct", 0) for u in us]),
                       "wall_min_median": statistics.median([u["wall_s"] for u in us]) / 60}
    acct = Counter()
    for m in B["msgs"]:
        if in_window(m["t"], w):
            acct[m["account"]] += m["usd"]
    return {"window": [iso(w[0]), iso(w[1])], "diga_usd": total, "all_projects_usd": all_usd,
            "by_kind": {k: {**v, "models": dict(v["models"]), "share": v["usd"] / (total or 1)} for k, v in by_kind.items()},
            "split": dict(split), "books": per_book, "subscription_pct": share(dict(acct), B["rates"]),
            "usd_by_account": dict(acct), "by_account": {k: {"usd": v, "week_pct": share({k: v}, B["rates"]), "plan": account_plans().get(k)}
                                                         for k, v in acct.items()}}


def book_totals(B, A, w) -> dict:
    out = defaultdict(lambda: {"units_usd": 0.0, "overhead_usd": 0.0, "other_runs_usd": 0.0, "done_units": 0, "pages": 0,
                               "vlm_calls": 0, "vlm_tokens": 0, "local_sec": Counter(), "wall_s": 0})
    for u in A["units"]:
        if not any(in_window(x["t0"], w) for x in u["attempts"]):
            continue
        b = out[u["book"]]
        b["units_usd"] += u["usd"]
        b["overhead_usd"] += sum(u["overhead_usd"].values())
        b["vlm_calls"] += u["vlm"]["calls"]
        b["vlm_tokens"] += u["vlm"]["input_tokens"] + u["vlm"]["output_tokens"]
        b["local_sec"].update(u["local_sec"])
        b["wall_s"] += u["wall_s"]
        if u["status"] == "done":
            b["done_units"] += 1
            b["pages"] += len(u["pages"])
    for r in B["runs"]:
        if r.get("kind") in ("project step", "fix/tool/trial") and len(r.get("books", [])) == 1:
            out[r["books"][0]]["other_runs_usd"] += sum(m["usd"] for m in r["msgs"] if in_window(m["t"], w))
    for b, v in A["vlm_unattributed"].items():
        out[b]["vlm_calls_outside_units"] = v["calls"]
    res = {}
    for b, v in sorted(out.items()):
        tot = v["units_usd"] + v["overhead_usd"] + v["other_runs_usd"]
        res[b] = {**v, "local_sec": dict(v["local_sec"]), "total_usd": tot,
                  "per_done_unit": tot / v["done_units"] if v["done_units"] else None,
                  "per_page": tot / v["pages"] if v["pages"] else None}
    return res


# ---------------------------------------------------------------- hooks for harness and viewer
def unit_line(slug: str, unit: str) -> str | None:
    """One line for `harness done`: what this unit cost so far (transcripts of the last 2 days). Never raises."""
    try:
        B = build(dt.datetime.now().timestamp() - 2 * 86400)
        A = attribute(B)
        write_costs(A["units"], slug)
        u = next((u for u in A["units"] if u["book"] == slug and u["unit"] == unit), None)
        if u is None:
            return None
        return (f"cost: {u['wall_s'] / 60:.0f} min, {u['tool_calls']} tool calls, {money(u['usd'])} API-equivalent "
                f"(+{money(sum(u['overhead_usd'].values()))} share of the run's start-up and steps), "
                f"week {pct(u['subscription'])}; vlm {u['vlm']['calls']} calls" + _models(u["vlm"]) + _local_models_summary(u)
                + f" (python -m diga.cost units {slug})")
    except Exception as e:      # a cost line must never stop a unit being accepted
        return f"cost: not computed ({type(e).__name__}: {e})"


def stored(slug: str) -> list[dict]:
    p = lib.home() / "sources" / slug / "costs.jsonl"
    return lib.read_jsonl(p) if p.exists() else []


def book_line(slug: str) -> str | None:
    """One line for `harness status`, from costs.jsonl as last written (cheap)."""
    rows = stored(slug)
    done = [r for r in rows if r["status"] == "done"]
    if not done:
        return None
    tot = [r["total_usd"] for r in done]
    return (f"cost: {len(done)} done units, median {money(statistics.median(tot))} a unit (incl. overhead), "
            f"{money(sum(tot))} in all; median vlm {statistics.median(r['vlm']['calls'] for r in done):.0f} calls a unit "
            f"(as of the last `python -m diga.cost` run)")


def viewer_json(slug: str) -> dict:
    """What the viewer's stats panel shows: the stored per-unit rows and their totals."""
    rows = stored(slug)
    done = [r for r in rows if r["status"] == "done"]
    tot = [r["total_usd"] for r in done]
    return {"units": rows, "prices": {"date": PRICE_DATE, "source": PRICE_SOURCE},
            "done": len(done), "usd": sum(tot), "median_usd": statistics.median(tot) if tot else None,
            "week_pct": sum((r.get("subscription_pct") or {}).get("pct", 0) for r in done),
            "vlm_calls": sum(r["vlm"]["calls"] for r in rows), "wall_s": sum(r["wall_s"] for r in rows)}


# ---------------------------------------------------------------- commands
def cmd_scan(a, say):
    B, w = _load(a, say)
    A = attribute(B)
    write_costs(A["units"])
    t = tally(B["msgs"])
    say(f"{len(B['runs'])} runs, {t['messages']} messages, API-equivalent {money(t['usd'])}; "
        f"{len(A['units'])} units written to library/sources/*/costs.jsonl")
    if t["unpriced"]:
        say(f"no price for: {t['unpriced']}")
    return {"runs": len(B["runs"]), "usd": t["usd"], "units": len(A["units"])}


def cmd_runs(a, say):
    B, w = _load(a, say)
    attribute(B)
    rows = [run_row(r, B["rates"]) for r in B["runs"] if (r["diga"] or a.all) and any(in_window(m["t"], w) for m in r["msgs"])]
    rows.sort(key=lambda r: r["start"])
    if not a.json:
        say(f"{'start':16} {'kind':14} {'model':7} {'wall':>6} {'tools':>5} {'in+cw':>9} {'cache rd':>11} {'out':>8} {'USD':>8} {'week %':>7}  name / units")
        for r in rows:
            mdl = max(r["models"], key=r["models"].get).replace("claude-", "").replace("-5-5", "")[:7]
            tk = r["tokens"]
            say(f"{r['start'][:16]} {r['kind'] or '':14} {mdl:7} {r['wall_s'] / 60:5.0f}m {r['tool_calls']:5} "
                f"{tk['input'] + tk['cache_write_5m'] + tk['cache_write_1h']:9,} {tk['cache_read']:11,} {tk['output']:8,} "
                f"{r['usd']:8.2f} {(r['subscription_pct'] or {}).get('pct', 0):7.2f}  {r['name'] or r['desc'] or r['id']} "
                f"{len(r['units'])} units")
    return rows


def cmd_units(a, say):
    B, w = _load(a, say)
    A = attribute(B)
    write_costs(A["units"], a.book)
    us = sorted((u for u in A["units"] if u["book"] == a.book), key=lambda u: u["attempts"][0]["t0"])
    rows = [unit_row(u) for u in us]
    if not a.json:
        say(f"{'unit':14} {'status':10} {'pages':>5} {'wall':>6} {'tools':>5} {'unit $':>7} {'+start':>7} {'+step':>7} {'+other':>7} {'total $':>8} {'week %':>16} {'vlm':>4} {'vlm tok':>8} {'gpu s':>6}")
        for u in us:
            o = u["overhead_usd"]
            gpu = sum(v for k, v in u["local_sec"].items() if _is_gpu_local_kind(k))
            say(f"{u['unit'][:14]:14} {u['status'][:10]:10} {len(u['pages']):5} {u['wall_s'] / 60:5.0f}m {u['tool_calls']:5} "
                f"{u['usd']:7.2f} {o.get('startup', 0):7.2f} {o.get('book_step', 0) + o.get('project_step', 0):7.2f} "
                f"{o.get('between', 0):7.2f} {u['total_usd']:8.2f} {pct(u['subscription']):>16} {u['vlm']['calls']:4} "
                f"{u['vlm']['input_tokens'] + u['vlm']['output_tokens']:8,} {gpu:6.0f}" + _models(u["vlm"]) + _local_models_summary(u))
        say(f"written: library/sources/{a.book}/costs.jsonl")
    return rows


def cmd_books(a, say):
    B, w = _load(a, say)
    A = attribute(B)
    write_costs(A["units"])
    res = book_totals(B, A, w)
    if not a.json:
        say(f"{'book':28} {'done':>4} {'pages':>5} {'units $':>8} {'overhead':>8} {'other':>7} {'total $':>8} {'$/unit':>7} {'$/page':>7} {'vlm':>5}")
        for b, v in res.items():
            say(f"{b[:28]:28} {v['done_units']:4} {v['pages']:5} {v['units_usd']:8.2f} {v['overhead_usd']:8.2f} {v['other_runs_usd']:7.2f} "
                f"{v['total_usd']:8.2f} {(v['per_done_unit'] or 0):7.2f} {(v['per_page'] or 0):7.2f} {v['vlm_calls']:5}")
    return res


def cmd_today(a, say):
    B, w = _load(a, say)
    A = attribute(B)
    write_costs(A["units"])
    s = summary(B, A, w)
    if not a.json:
        say(f"window {s['window'][0]} .. {s['window'][1] or 'now'}: dig-a {money(s['diga_usd'])} API-equivalent "
            f"(all projects on this machine {money(s['all_projects_usd'])}); weekly limit used: {pct(s['subscription_pct'])}")
        for k, v in s["by_account"].items():
            say(f"  account {k} ({v['plan'] or 'plan not recorded'}): {money(v['usd'])} = {pct(v['week_pct'])} of its week"
                + (" (rate borrowed: no readings of its own)" if (v["week_pct"] or {}).get("borrowed") else ""))
        for k, v in sorted(s["by_kind"].items(), key=lambda kv: -kv[1]["usd"]):
            say(f"  {k:16} {v['runs']:3} runs {money(v['usd']):>10} {v['share']:6.1%}  {v['models']}")
        tot = sum(s["split"].values()) or 1
        say("  split: " + ", ".join(f"{k} {money(v)} ({v / tot:.0%})" for k, v in sorted(s["split"].items(), key=lambda kv: -kv[1])))
        say(f"  {'book':26} {'done':>4} {'median $':>8} {'q1-q3':>13} {'min-max':>13} {'direct':>6} {'vlm/unit':>8} {'week %/unit':>11}")
        for b, v in s["books"].items():
            say(f"  {b[:26]:26} {v['done_units']:4} {v['median_usd']:8.2f} {v['q1']:6.2f}-{v['q3']:<6.2f} {v['min']:6.2f}-{v['max']:<6.2f} "
                f"{v['direct_share']:6.0%} {v['vlm_calls_median']:8.0f} {v['subscription_pct_median']:11.2f}")
        _say_rates(B, say)
    return s


def _say_rates(B, say):
    for acct, r in B["rates"].items():
        if r.get("usd_per_pct"):
            say(f"  calibration {acct}: {money(r['usd_per_pct'])} per 1% of the week ({money(r['lo'])}-{money(r['hi'])} from whole-percent "
                f"readings; intervals {money(r['spread'][0])}-{money(r['spread'][1])}), {r['points']} readings")
        else:
            say(f"  calibration {acct}: {r['points']} reading(s), not enough for a rate")


def cmd_calibrate(a, say):
    if a.plan:
        if not a.account:
            raise lib.DigaError("--plan needs --account (see the list below for the ids)")
        with open(calibration_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps({"account": a.account, "plan": a.plan, "by": lib.who(a.by), "recorded": lib.now()}) + "\n")
        say(f"{a.account} is on {a.plan}")
    if a.percent is not None:
        if not a.at:
            raise lib.DigaError("--at TIME is needed with --percent (when /usage showed it)")
        rec = {"at": _date(a.at), "percent": a.percent, "account": a.account, "by": lib.who(a.by), "note": a.note,
               "recorded": lib.now()}
        with open(calibration_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        say(f"recorded {a.percent}% at {rec['at']} ({a.account or 'account active then'})")
    B, w = _load(a, say)
    tl = B["timeline"]
    if not a.json:
        say("logins (machine-wide; accounts by hashed address):")
        for t, acc in tl:
            say(f"  {iso(t)}  {acc}")
        for acct, r in B["rates"].items():
            say(f"{acct}:")
            for o in r["readings"]:
                say(f"  {o['at']}  {o['percent']:3}%  {o['source']}")
            for i in r["intervals"]:
                say(f"  {i['from'][5:16]} -> {i['to'][5:16]}  +{i['pct']}%  {money(i['usd'])}  "
                    f"{money(i['usd_per_pct']) if i['usd_per_pct'] else '-'} per 1%")
        _say_rates(B, say)
        plans = account_plans()
        for p_, v in PLAN_PRIORS.items():
            acc = [k for k, pl in plans.items() if pl == p_]
            say(f"  prior {p_:13} ${v['usd_per_week'][0]:,}-${v['usd_per_week'][1]:,} a week ({v['source']})" + (f"  <- {', '.join(acc)}" if acc else ""))
    return {"timeline": [[iso(t), a_] for t, a_ in tl], "rates": B["rates"]}


def parser():
    p = argparse.ArgumentParser(prog="dig-a cost", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--json", action="store_true")
        sp.add_argument("--since", help="date or time (Europe/Madrid unless given)")
        sp.add_argument("--until")
        sp.add_argument("--today", action="store_true")
        sp.add_argument("--days", type=int, help="read transcripts changed in the last N days (default 14)")
        return sp
    common(sub.add_parser("scan", help="parse the transcripts and write costs.jsonl")).set_defaults(fn=cmd_scan)
    sp = common(sub.add_parser("runs", help="one line per agent run"))
    sp.add_argument("--all", action="store_true", help="include runs outside diga")
    sp.set_defaults(fn=cmd_runs)
    sp = common(sub.add_parser("units", help="one line per unit of a book"))
    sp.add_argument("book")
    sp.set_defaults(fn=cmd_units)
    common(sub.add_parser("books", help="totals per book")).set_defaults(fn=cmd_books)
    common(sub.add_parser("today", help="today's summary, or --since/--until")).set_defaults(fn=cmd_today)
    sp = common(sub.add_parser("calibrate", help="record a /usage reading; show the rate per account"))
    sp.add_argument("--percent", type=float)
    sp.add_argument("--at")
    sp.add_argument("--account", help="account id (acct-xxxxxxxx); default: the one logged in at --at")
    sp.add_argument("--plan", choices=sorted(PLAN_PRIORS), help="record the account's plan (with --account)")
    sp.add_argument("--note")
    sp.add_argument("--by")
    sp.set_defaults(fn=cmd_calibrate)
    return p


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    err = lambda *x: print(*x, file=sys.stderr if a.json else sys.stdout)
    try:
        res = a.fn(a, err)
    except lib.DigaError as e:
        print(f"dig-a: {e}", file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(res, default=lambda o: dict(o) if isinstance(o, Counter) else str(o), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
