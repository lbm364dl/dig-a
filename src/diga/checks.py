from __future__ import annotations

import re

from . import numfmt, structure
from .structure import NOT_DATA


def number(s: str | None, fmt=None):
    return numfmt.value(s, fmt)


_GLUED_PERCENT = re.compile(r"^(?P<fig>.*?\d)\s+[\d.,]+\s*%\s*$", re.S)


def unglue_percent(s: str | None) -> str | None:
    # print-fact: a percentage printed in italics under a figure is read into the figure's cell
    m = _GLUED_PERCENT.match(s or "")
    return m.group("fig") if m else s


def tolerance(spec):
    if spec in (None, "", 0):
        return 0.0, 0.0
    if isinstance(spec, dict):
        return float(spec.get("abs", 0)), float(spec.get("rel", 0))
    if isinstance(spec, str) and spec.strip().endswith("%"):
        return 0.0, float(spec.strip()[:-1].replace(",", ".")) / 100
    return float(spec), 0.0


def _relation(vec, total, members, mean=False, tol=(0.0, 0.0)):
    comparable, matches, bad, near = 0, 0, [], []
    big = 0
    for k, t in enumerate(vec[total]):
        ms = [vec[m][k] for m in members]
        if t is None or t == 0 or sum(m is not None for m in ms) < 2:
            continue
        if mean and any(m is None for m in ms):
            continue
        comparable += 1
        s = sum(m or 0 for m in ms)
        if (abs(s / len(ms) - t) <= (0.0051 if isinstance(t, float) else 0.5)) if mean else (abs(s - t) < 1e-9):
            matches += 1
            big = max(big, abs(t))
        elif not mean and abs(s - t) <= max(tol[0], tol[1] * abs(t)) + 1e-9:
            near.append((k, t, s))
        else:
            bad.append((k, t, round(s / len(ms), 3) if mean else s))
    return comparable, matches, bad, near, big


def _holds(comparable, matches):
    return matches >= 2 and matches / comparable >= 0.6


def mine_sums(ids: list[str], vec: dict[str, list], tol=(0.0, 0.0), no_total: set | None = None) -> list[dict]:
    found, totals, in_block = [], [], set()
    block_of = {}
    strong_block = set()
    t_abs, t_rel = tol
    for i, total in enumerate(ids):
        best = None
        if no_total and total in no_total:
            continue
        tv = vec[total]
        nz = [(k, t) for k, t in enumerate(tv) if t is not None and t != 0]
        if len(nz) < 2:
            continue
        nz_k = [k for k, _ in nz]
        nz_t = [t for _, t in nz]
        nz_lim = [max(t_abs, t_rel * abs(t)) + 1e-9 for t in nz_t]
        nz_mean_lim = [0.0051 if isinstance(t, float) else 0.5 for t in nz_t]
        m_nz = len(nz)

        def consider(members, of, mean=False):
            nonlocal best
            c, m, bad, near, big = _relation(vec, total, members, mean, tol)
            if mean and bad and (m < 3 or m / c < 0.75):
                return
            if bad and c <= 3 and big <= 5:
                return
            if bad and c <= 3 and of == "blocks":
                return
            if c and _holds(c, m) and (best is None or (m / c, m) > (best["matches"] / best["comparable"], best["matches"])):
                best = {"total": total, "members": members, "comparable": c, "matches": m, "bad": bad, "near": near, "of": of}

        def scan_seq(seq, of, mean=False, stop_on_hit=False, check_blocks=False):
            """Walk candidate members incrementally and verify hits with `_relation`."""
            sums = [0.0] * m_nz
            cnt = [0] * m_nz
            for step, rid in enumerate(seq):
                rv = vec[rid]
                for p in range(m_nz):
                    v = rv[nz_k[p]]
                    if v is not None:
                        sums[p] += v
                        cnt[p] += 1
                length = step + 1
                if length < (3 if mean else 2):
                    continue
                c = m = 0
                if mean:
                    for p in range(m_nz):
                        if cnt[p] == length:
                            c += 1
                            if abs(sums[p] / length - nz_t[p]) <= nz_mean_lim[p]:
                                m += 1
                else:
                    for p in range(m_nz):
                        if cnt[p] >= 2:
                            c += 1
                            if abs(sums[p] - nz_t[p]) < 1e-9:
                                m += 1
                if c and _holds(c, m):
                    members = seq[:length]
                    if check_blocks:
                        members = list(reversed(members))
                        if any(r in block_of and not set(block_of[r]) <= set(members) for r in members):
                            continue
                    elif of in ("blocks", "mean"):
                        members = list(reversed(members))
                    consider(members, of, mean=mean)
                    if stop_on_hit and best is not None:
                        return

        if i >= 2:
            scan_seq(ids[i - 1::-1], "lines", check_blocks=True)
        if best is None:
            units = [r for r in ids[:i] if r not in in_block]
            if len(units) >= 2:
                scan_seq(units[::-1], "blocks", stop_on_hit=True)
            if in_block - strong_block:
                first = best
                best = None
                units = [r for r in ids[:i] if r not in strong_block]
                if len(units) >= 2:
                    scan_seq(units[::-1], "blocks", stop_on_hit=True)
                if first and (best is None or (first["matches"] / first["comparable"], first["matches"]) >= (best["matches"] / best["comparable"], best["matches"])):
                    best = first
        # print-fact: a total may be printed above its parts
        if best is None and i + 2 < len(ids):
            scan_seq(ids[i + 1:min(len(ids), i + 41)], "lines below")
        if best is None and i >= 3:
            scan_seq(ids[i - 1::-1], "mean", mean=True)
        if best:
            found.append(best)
            if best["of"] == "lines below":
                totals.append(total)
                in_block.update(best["members"])
            elif best["of"] != "mean":
                totals.append(total)
                block_of[total] = best["members"]
                in_block.update(best["members"])
                if not best["bad"] and best["matches"] >= 3:
                    strong_block.update(best["members"])
            else:
                in_block.add(total)
    return found


_RATE_LABEL = re.compile(r"\bper\s*(1[\s._]?000|100|10[\s._]?000)\b|%|procent|percent|pro mille|‰", re.I)


def _strided_columns(ids, vec, tol):
    # print-fact: a total column may add every 2nd or 3rd column before it (granted / refused pairs, male / female / total triples)
    found = []
    for i, total in enumerate(ids):
        best = None
        for k in (2, 3):
            members = ids[i - k::-k][::-1] if i - k >= 0 else []
            for m in range(2, len(members) + 1):
                sel = members[-m:]
                c, mt, bad, near, big = _relation(vec, total, sel, False, tol)
                if c and _holds(c, mt) and mt >= 3 and mt / c >= 0.8 and not (bad and c <= 3 and big <= 5) \
                        and (best is None or (mt / c, mt) > (best["matches"] / best["comparable"], best["matches"])):
                    best = {"total": total, "members": sel, "comparable": c, "matches": mt, "bad": bad, "near": near, "of": f"every {k}th column"}
        if best:
            found.append(best)
    return found


def _last_place(text, value, fmt) -> int:
    t = re.sub(r"[^\d.,]", "", str(text or ""))
    dec = getattr(fmt, "decimal", None)
    if dec and dec in t:
        return len(t.rsplit(dec, 1)[1])
    m = re.search(r"[.,](\d+)$", t)
    return len(m.group(1)) if m and isinstance(value, float) and not float(value).is_integer() else 0


def mean_relation(st: dict, row: str, grid: dict, cols: list[str], start: int, fmt=None) -> dict | None:
    of = [r for r in ((st.get("roles") or {}).get(row) or {}).get("of") or [] if r in grid]
    if len(of) < 2:
        return None
    rel = {"axis": "rows", "total": row, "members": of, "of": "mean", "recorded": True, "comparable": 0, "matches": 0, "bad": [], "near": []}
    for k in range(start, len(cols)):
        t = grid[row][k]
        vs = [grid[m][k] for m in of]
        if t is None or any(v is None for v in vs):
            continue
        rel["comparable"] += 1
        places = _last_place(st["rows"][row].get(cols[k]), t, fmt)
        mean = sum(vs) / len(vs)
        if abs(mean - t) <= 0.5 * 10 ** -places + 1e-9:
            rel["matches"] += 1
        else:
            rel["bad"].append({"row": row, "col": cols[k], "printed": t, "sum": round(mean, places + 2)})
    return rel if rel["comparable"] else None


def _recorded(st: dict) -> dict[str, str]:
    return {r: v["role"] for r, v in (st.get("roles") or {}).items() if r in st["rows"]}


def _covered(st: dict) -> set:
    out = {(x, c) for r, ss in (st.get("spans") or {}).items() for sp in ss for x in [r] + list(sp.get("down") or [])
           for c in sp["cols"] if (x, c) != (r, sp["anchor"])}
    if st.get("holds") and st.get("columns"):
        out |= {(r, c) for (r, c), h in structure.held_for(st).items() if r != h["row"]}      # a figure printed once for these lines
    return out


_WORD = re.compile(r"[^\W\d_]{2}")
_STUB_NAME = re.compile(r"(labels?|stub|row_?labels?)", re.I)


def _carries_words(st: dict, col: str, fmt=None) -> list[str]:
    vals = [(r, str(cells.get(col) or "").strip()) for r, cells in st["rows"].items()]
    vals = [(r, v) for r, v in vals if v.strip(" -–—_.…,\"'»„") != ""]
    words = [r for r, v in vals if number(unglue_percent(v), fmt) is None and _WORD.search(v)]
    return words if len(words) >= 2 or (words and len(words) * 5 >= len(vals)) else []


def holds_labels(st: dict, fmt=None) -> bool:
    # print-fact: a table split across a spread may print its labels on the left page only, so the right page's first column is figures
    if not st.get("columns"):
        return True
    c0 = st["columns"][0]
    if _STUB_NAME.fullmatch(str(c0["id"])) or _STUB_NAME.fullmatch(str(c0.get("name") or "")):
        return True
    rec = _recorded(st)
    if any(rec.get(r) in ("section", "item") and number(unglue_percent(str(st["rows"][r].get(c0["id"]) or "")), fmt) is None
           and _WORD.search(str(st["rows"][r].get(c0["id"]) or "")) for r in st["rows"]):
        return True
    return bool(_carries_words(st, c0["id"], fmt))


def first_column_may_add(st: dict, fmt=None) -> bool:
    # print-fact: figures printed before the labels (a line number, a code, a rate) key the line and are not a quantity of it
    if holds_labels(st, fmt):
        return False
    return not (len(st["columns"]) > 1 and _carries_words(st, st["columns"][1]["id"], fmt))


def table_sums(st: dict, fmt=None, sum_tolerance=None, as_printed: bool = True) -> list[dict]:
    if not as_printed:
        from .element import with_restored
        st = with_restored(st)
    return _table_sums(st, fmt, sum_tolerance)


def figure_columns(st: dict, fmt=None) -> list[int]:
    return _table_sums(st, fmt, None, columns_only=True)


def first_column_adds(st: dict, fmt=None) -> bool:
    return 0 in figure_columns(st, fmt)


def value_columns(st: dict, fmt=None) -> list[str]:
    ids = [c["id"] for c in st["columns"]]
    return ids if ids and first_column_adds(st, fmt) else ids[1:]


def _table_sums(st: dict, fmt=None, sum_tolerance=None, columns_only: bool = False):
    cols = [c["id"] for c in st["columns"]]
    rows = list(st["rows"])
    rec = _recorded(st)
    silent = {r for r, v in rec.items() if v in NOT_DATA}
    grid = {r: [None if r in silent else number(unglue_percent(st["rows"][r].get(c)), fmt) for c in cols] for r in rows}
    names = {c["id"]: (c.get("name") or c["id"]).lower() for c in st["columns"]}
    heads: dict[str, str] = {}
    for h in st.get("header") or []:
        for c in h.get("cols", []):
            if c in names:
                heads[c] = heads.get(c, "") + " " + str(h.get("text", "")).lower()
    spread = {r: list(v) for r, v in grid.items()}
    for r, ss in (st.get("spans") or {}).items():
        if r in spread and r not in silent:
            for sp in ss:
                v = number(unglue_percent(st["rows"][r].get(sp["anchor"])), fmt)
                for c in sp["cols"]:
                    if c in cols:
                        spread[r][cols.index(c)] = v

    def addable(k):
        if re.search(r"%|percent|procent|pct|p\.\s*c\.|index|ratio|verhouding|^years?$|^jaar|^année|per[\s_]*(1[\s._]?000|100\b|km|ha\b|head|hoofd|inw)|‰|dichtheid|density", names[cols[k]]):
            return False
        if re.search(r"\bgem\.|gemiddeld|\baver\.|\baverages?\b|\bavg\b|\bmean\b|%|percent|procent", names[cols[k]] + " " + heads.get(cols[k], "")):
            return False
        if re.search(r"(^|[\s_./])per([\s_.]|$)|(^|[\s_])(rates?|ratio|proportion|prices?|each)([\s_.,]|$)|per\s*(cent|head|acre|ton|inhab)",
                     names[cols[k]] + " " + heads.get(cols[k], "")):
            return False
        if re.fullmatch(r"\s*((jaar|years?|ann[ée]es?|jahre?|anno|año)\s*/?\s*)+", heads.get(cols[k], ""), re.I):
            return False
        vals = [grid[r][k] for r in rows if grid[r][k] is not None]
        # print-fact: a page may print its line numbers (1, 2, 3 … down the page)
        # print-fact: a right-hand page may repeat the line numbers at its right edge to follow the lines across the fold
        if len(vals) >= 4 and all(float(v).is_integer() for v in vals) and all(b - a == 1 for a, b in zip(vals, vals[1:])) and \
                (vals[0] == 1 or re.match(r"(n|no|nr|nos|num\w*|n[°º]|#|line|lin|regel\w*|ligne|row|r[ée]f)([\s_.]|$)", names[cols[k]])):
            return False
        return not (vals and all(float(v).is_integer() and 1700 <= v <= 2050 for v in vals))
    def numeric(k):
        n = sum(spread[r][k] is not None for r in rows)
        text = sum(spread[r][k] is None and (st["rows"][r].get(cols[k]) or "").strip(" -–—_.") != "" for r in rows)
        return n >= 2 and n >= 2 * text
    numeric_cols = [k for k, c in enumerate(cols) if (k > 0 or first_column_may_add(st, fmt)) and numeric(k) and addable(k)]
    first = bool(numeric_cols) and numeric_cols[0] == 0
    if columns_only:
        return numeric_cols
    # print-fact: two lists may be printed side by side, sharing the lines but not the totals
    out = []
    def wordy(k):
        vals = [(st["rows"][r].get(cols[k]) or "").strip() for r in rows]
        vals = [v for v in vals if v.strip(" -–—_.…,\"") != ""]
        return len(vals) >= 2 and sum(number(v, fmt) is None and not re.search(r"\d", v) and bool(re.search(r"[^\W\d_]{2}", v)) for v in vals) * 2 > len(vals)
    splits = [k for k in range(1 if first else 2, len(cols)) if not numeric(k) and wordy(k) and any(j < k for j in numeric_cols) and any(j > k for j in numeric_cols)]
    groups, cur = [], []
    for k in numeric_cols:
        if cur and any(cur[-1] < s_ < k for s_ in splits):
            groups.append(cur)
            cur = []
        cur.append(k)
    if cur:
        groups.append(cur)
    no_total = {r for r, v in rec.items() if v not in ("total", "subtotal")}
    means = {r for r, v in rec.items() if v == "mean"}
    for gi, grp in enumerate(groups):
        down = {r: [spread[r][k] for k in grp] for r in rows}
        for rel in mine_sums(rows, down, tolerance(sum_tolerance), (no_total or None) if gi == 0 else None):
            rel["axis"] = "rows"
            rel["bad"] = [{"row": rel["total"], "col": cols[grp[k]], "printed": t, "sum": s} for k, t, s in rel["bad"]]
            rel["near"] = [{"row": rel["total"], "col": cols[grp[k]], "printed": t, "sum": s} for k, t, s in rel["near"]]
            if len(groups) > 1:
                rel["list"] = gi + 1
            out.append(rel)
    ncols = [cols[k] for k in numeric_cols]
    rate_row = {r: bool(_RATE_LABEL.search(" ".join(str(v) for v in st["rows"][r].values() if number(v, fmt) is None))) for r in rows}
    across = {cols[k]: [None if rate_row[r] else grid[r][k] for r in rows] for k in numeric_cols}
    every = {cols[k]: [None if rate_row[r] else grid[r][k] for r in rows] for k in range(0 if first else 1, len(cols))}
    contiguous = [rel for grp in groups for rel in mine_sums([cols[k] for k in grp], {cols[k]: across[cols[k]] for k in grp}, tolerance(sum_tolerance))]
    seen = {r["total"] for r in contiguous}
    for rel in contiguous + [r for r in _strided_columns(cols[0 if first else 1:], every, tolerance(sum_tolerance)) if r["total"] not in seen]:
        rel["axis"] = "columns"
        rel["bad"] = [{"row": rows[k], "col": rel["total"], "printed": t, "sum": s} for k, t, s in rel["bad"]]
        rel["near"] = [{"row": rows[k], "col": rel["total"], "printed": t, "sum": s} for k, t, s in rel["near"]]
        out.append(rel)
    held = {(r, c) for r in rows for c in cols if "?" in str(st["rows"][r].get(c) or "")}
    if held:
        for rel in out:
            cells = (lambda b: [(rel["total"], b["col"])] + [(m, b["col"]) for m in rel["members"]]) if rel["axis"] == "rows" else \
                    (lambda b: [(b["row"], rel["total"])] + [(b["row"], m) for m in rel["members"]])
            keep = [b for b in rel["bad"] if not any(x in held for x in cells(b))]
            if len(keep) != len(rel["bad"]):
                rel["unread"] = [b for b in rel["bad"] if b not in keep]
                rel["bad"] = keep
    mined = {(rel["total"], cols[k]) for rel in out if rel["axis"] == "rows" for k in numeric_cols
             if spread[rel["total"]][k] is not None and sum(spread[m][k] is not None for m in rel["members"]) >= 2}
    out += block_sums(st, rows, cols, grid, numeric_cols, rec, fmt, tolerance(sum_tolerance), mined)
    out += [m for r in means if (m := mean_relation(st, r, grid, cols, 0 if first else 1, fmt))]
    if st.get("spans") or st.get("holds"):
        for rel in out:
            if not rel.get("terms"):
                _span_readings(st, rel, cols, grid, fmt, tolerance(sum_tolerance))
    for rel in out:
        for b in rel.get("bad") or []:
            nf = not_figure_cells(st, rel, b, fmt)
            if nf:
                b["not_figures"] = nf
        if not rel.get("terms") and rel.get("of") != "mean":
            unf = []
            if rel["axis"] == "rows":
                for c in cols:
                    t = _cell_text(st["rows"][rel["total"]].get(c))
                    if numfmt.not_a_figure(unglue_percent(t), fmt) and sum(grid[m][cols.index(c)] is not None for m in rel["members"]) >= 2:
                        unf.append({"row": rel["total"], "col": c, "text": t.strip()})
            else:
                for r in rows:
                    t = _cell_text(st["rows"][r].get(rel["total"]))
                    if r not in silent and numfmt.not_a_figure(unglue_percent(t), fmt) and \
                            sum(grid[r][cols.index(m)] is not None for m in rel["members"] if m in cols) >= 2:
                        unf.append({"row": r, "col": rel["total"], "text": t.strip()})
            if unf:
                rel["unfigured"] = unf
    rates = {cols[k] for k in numeric_cols if rate_column(names[cols[k]], heads.get(cols[k], ""))}
    for rel in out if rates else ():
        moved = [b for b in rel.get("bad") or [] if b["col"] in rates]
        if moved:
            rel["bad"] = [b for b in rel["bad"] if b["col"] not in rates]
            rel["rate"] = moved
    return out


def _cell_text(v) -> str:
    if isinstance(v, dict):
        v = v.get("text")
    return "" if v is None else str(v)


def sum_cells(rel: dict, b: dict) -> tuple[list[tuple], list[tuple]]:
    if rel.get("terms"):
        return [(r, c) for r, c, _ in rel["terms"]["total"]], [(r, c) for r, c, _ in rel["terms"]["members"]]
    if rel["axis"] == "rows":
        return [(rel["total"], b["col"])], [(m, b["col"]) for m in rel["members"]]
    return [(b["row"], rel["total"])], [(b["row"], m) for m in rel["members"]]


def not_figure_cells(st: dict, rel: dict, b: dict, fmt=None) -> list[dict]:
    rows = list(st["rows"])
    rec = _recorded(st)
    silent = {r for r, v in rec.items() if v in NOT_DATA}
    tcells, mcells = sum_cells(rel, b)
    if rel.get("terms") and mcells:
        pos = {r: i for i, r in enumerate(rows)}
        mcols = sorted({c for _, c in mcells})
        lo = min(pos[r] for r, _ in mcells if r in pos)
        hi = max(pos[r] for r, _ in tcells if r in pos)
        for r in rows[lo:hi]:
            if r in silent or rec.get(r) in ("total", "subtotal"):
                continue
            mcells += [(r, c) for c in mcols if (r, c) not in mcells]
    out = []
    for r, c in mcells:
        if r in silent:
            continue
        t = _cell_text((st["rows"].get(r) or {}).get(c))
        if numfmt.not_a_figure(unglue_percent(t), fmt):
            out.append({"row": r, "col": c, "text": t.strip()})
    return out


_LETTER_DIGIT = re.compile(r"\d[^\W\d_]|[^\W\d_]\d")


def stray_cells(st: dict, fmt=None) -> list[dict]:
    if not st.get("columns") or not st.get("rows"):
        return []
    rec = _recorded(st)
    silent = {r for r, v in rec.items() if v in NOT_DATA}
    cols = [c["id"] for c in st["columns"]]
    stub = holds_labels(st, fmt)
    out = []
    for k, c in enumerate(cols):
        if k == 0 and stub:
            continue
        vals = [(r, _cell_text(st["rows"][r].get(c)).strip()) for r in st["rows"] if r not in silent]
        vals = [(r, v) for r, v in vals if v]
        figs = sum(number(unglue_percent(v), fmt) is not None for _, v in vals)
        other = sum(number(unglue_percent(v), fmt) is None and v.strip(" -–—_.…·,\"'»„") != "" for _, v in vals)
        if figs < 3 or figs < 2 * other:
            continue
        # print-fact: a reader puts a letter, '!' or '|' for a digit it did not make out
        # print-fact: a letter at a figure's edge is a printed code as often as a misread
        lettered = [r for r, v in vals if _LETTER_DIGIT.search(v)]
        for r, v in vals:
            x = numfmt.stray_figure(v, fmt)
            if x:
                if x["edge_letter"] and [q for q in lettered if q != r]:
                    continue
                if x["letters"] and len(lettered) >= 3 and not any(ch in numfmt.STRAY_SYMBOLS for ch in x["stray"]):
                    continue
                out.append({"row": r, "col": c, "text": v, "kind": "stray", "stray": x["stray"], "reads": x["reads"], "values": x["values"]})
            elif _MARKS_ONLY.fullmatch(v) and numfmt.not_a_figure(v, fmt):
                out.append({"row": r, "col": c, "text": v, "kind": "marks", "stray": "", "reads": [], "values": []})
    return out


_MARKS_ONLY = re.compile(r"[+\-−–]?\s*[\d.,]+(?:\s+[\d.,]+)*")


def rate_column(name: str, head: str = "") -> bool:
    # print-fact: 'yield' alone names a harvest that adds as often as a rate
    t = f"{name or ''} {head or ''}".lower()
    return bool(_RATE_UNIT.search(t) or _PER_AREA.search(t) or _PRICE.search(t))


# print-fact: a table narrow on space may print an area unit with its own stops ('h.a' for hectárea)
_AREA = r"(ha|h\.\s*a\.?|hect\w*|hekt\w*|ettar\w*|acres?|ac|bouws?|head|t[êe]te|kopf|cabeza|capita|inhab\w*)"
_RATE_UNIT = re.compile(r"(?<![^\W\d_])(kg|kgs|kilos?|kilogram\w*|q|qx|qu|ql|quintal\w*|dz|dt|doppelzentner|t|tons?|tonnes?|bu|bush\w*|"
                        r"lbs?|cwt|hl|hectol\w*|piculs?|pikols?)\.?\s*/\s*" + _AREA + r"(?![^\W\d_])")
_PER_AREA = re.compile(r"(?<![^\W\d_])(par|pro|por|je|à\s+l'|a\s+la|all')\s*" + _AREA + r"(?![^\W\d_])")
_PRICE = re.compile(r"(?<![^\W\d_])(precios?|prices?|prix|preis\w*|prezz\w*)(?![^\W\d_])")


def _unit_key(t) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip().rstrip(".").casefold()


def sub_columns(st: dict, fmt=None) -> dict:
    fmt = numfmt.coerce(fmt) if not isinstance(fmt, numfmt.Format) else fmt
    decl = {_unit_key(m): (m, r) for m, r in (fmt.sub_units or ())}
    if not decl:
        return {}
    cols = [c["id"] for c in st["columns"]]
    rows = list(st["rows"])
    rec = _recorded(st)
    out = {}
    for k, c in enumerate(cols):
        if k < 2:
            continue
        marks = [(i, _unit_key(st["rows"][r].get(c))) for i, r in enumerate(rows) if rec.get(r) == "units" and _unit_key(st["rows"][r].get(c))]
        heads = [_unit_key(h.get("text")) for h in st.get("header") or [] if h.get("cols") == [c]]
        marks = [(i, m) for i, m in marks if m in decl]
        heads = [m for m in heads if m in decl]
        if not marks and not heads:
            continue
        radix = {}
        if len({m for _, m in marks} | set(heads)) == 1:
            r_ = decl[(marks[0][1] if marks else heads[0])][1]
            radix = {r: r_ for r in rows}
        else:
            # print-fact: the lines above a column's first units line may have had their unit printed on another page
            cur = decl[heads[0]][1] if heads else None
            at = dict(marks)
            for i, r in enumerate(rows):
                if i in at:
                    cur = decl[at[i]][1]
                radix[r] = cur
        out[c] = {"main": cols[k - 1], "radix": radix, "mark": decl[(marks[0][1] if marks else heads[0])][0]}
    return out


def compound_text(v, radix: int | None) -> str:
    if not radix:
        return str(int(v) if float(v).is_integer() else v)
    sign = "-" if v < 0 else ""
    a, b = divmod(abs(int(v)), radix)
    return f"{sign}{a:,}".replace(",", ".") + f" + {b}/{radix}"


_HELD, _NOUNIT = "held", "no unit"


def _through(t, s, offs: list) -> list | None:
    from itertools import combinations
    offs = offs[:8]
    for n in range(1, len(offs) + 1):
        for pick in combinations(offs, n):
            if abs(t - (s - sum(o for _, o in pick))) < 1e-9:
                return [m for m, _ in pick]
    return None


def _places(s) -> int:
    return _decimals(str(s or "")) or 0
_BLOCK_OF = {"same": "block", "stepped": "block, total in the next column", "totals": "totals"}


def block_sums(st: dict, rows, cols, grid, numeric_cols, rec, fmt=None, tol=(0.0, 0.0), skip: set | None = None) -> list[dict]:
    totals = [r for r in rows if rec.get(r) in ("subtotal", "total")]
    if not totals:
        return []
    subs = sub_columns(st, fmt)
    sub_of = {v["main"]: s for s, v in subs.items()}
    idx = {c: k for k, c in enumerate(cols)}
    silent = {r for r, v in rec.items() if v in NOT_DATA}
    V = []
    for k in numeric_cols:
        c = cols[k]
        if c in subs:
            continue
        V.append((c, sub_of.get(c) if sub_of.get(c) in [cols[j] for j in numeric_cols] or sub_of.get(c) in subs else None))
    raw = lambda r, c: str(st["rows"][r].get(c) or "")

    def terms(r, v):
        c, s = V[v]
        if s is None:
            return [(r, c, 1)]
        R = subs[s]["radix"].get(r)
        return [(r, c, R), (r, s, 1)]

    def val(r, v):
        if r in silent:
            return None
        c, s = V[v]
        if "?" in raw(r, c) or (s and "?" in raw(r, s)):
            return _HELD
        m = grid[r][idx[c]]
        if s is None:
            return m
        b = grid[r][idx[s]]
        if m is None and b is None:
            return None
        R = subs[s]["radix"].get(r)
        if R is None:
            return _NOUNIT
        return (m or 0) * R + (b or 0)

    is_tot = lambda r: rec.get(r) in ("subtotal", "total")
    pos = {r: i for i, r in enumerate(rows)}
    heads = structure.reach(st)["heads"] if any(rec.get(r) in structure.HEADING for r in rows) else {}

    def opens(h, j):
        if rec.get(h) not in structure.HEADING:
            return False
        got = heads.get(h)
        if not got or got["how"] == "assumed":
            return True
        prev = next((r for r in reversed(rows[:j]) if not is_tot(r) and r not in silent), None)
        return prev is None or pos[prev] <= pos[h] or prev in got["rows"]
    cands = {}
    for T in totals:
        i = pos[T]
        for v in range(len(V)):
            if val(T, v) is None or (T, V[v][0]) in (skip or ()):
                continue
            # print-fact: totals printed one under another may be parts and their total, the last adding all the lines above the run
            # print-fact: totals printed one under another may be a block's total and the page total, the last not adding the block's lines
            j = i
            k = i
            while k + 1 < len(rows) and is_tot(rows[k + 1]) and val(rows[k + 1], v) is not None:
                k += 1
            f = i
            while f > 0 and is_tot(rows[f - 1]) and val(rows[f - 1], v) is not None:
                f -= 1
            if k > f:
                bef = [r for r in rows[:f] if opens(r, f) or (is_tot(r) and val(r, v) is not None)]
                p0 = pos[bef[-1]] if bef else -1
                above = [val(r, v) for r in rows[p0 + 1:f] if not is_tot(r) and val(r, v) is not None]
                last = val(rows[k], v)
                run_v = [val(r, v) for r in rows[f:k]]
                ok = lambda xs: not any(x in (_HELD, _NOUNIT) for x in xs + [last])
                parts = (len(run_v) >= 2 and ok(run_v) and abs(last - sum(run_v)) < 1e-9) or (len(above) >= 2 and ok(above) and abs(last - sum(above)) < 1e-9)
                if parts and i < k:
                    continue
                if parts:
                    j = f
            before = [r for r in rows[:j] if opens(r, j) or (is_tot(r) and (val(r, v) is not None or (v + 1 < len(V) and val(r, v + 1) is not None)))]
            p = pos[before[-1]] if before else -1
            got = []
            same = [r for r in rows[p + 1:i] if not is_tot(r) and val(r, v) is not None]
            if len(same) >= 2 and not all(rec.get(r) == "carried" for r in same):
                got.append(("same", same, v))
            # print-fact: a heading inside a section (a country over its own lines) may stand within the block its section's total adds
            sect = [r for r in rows[:j] if rec.get(r) == "section" or (is_tot(r) and (val(r, v) is not None or (v + 1 < len(V) and val(r, v + 1) is not None)))]
            p2 = pos[sect[-1]] if sect else -1
            if p2 < p:
                wide = [r for r in rows[p2 + 1:i] if not is_tot(r) and val(r, v) is not None]
                xs = [val(r, v) for r in wide] + [val(T, v)]
                nxt = next((r for r in rows[i + 1:] if not is_tot(r) and r not in silent), None)
                # print-fact: a total the next section heading (or the table's end) follows closes its section, not the heading above it
                ends = nxt is None or rec.get(nxt) == "section"
                fits = not any(x in (_HELD, _NOUNIT) for x in xs) and abs(xs[-1] - sum(xs[:-1])) < 1e-9
                if len(wide) > len(same) and len(wide) >= 2 and not all(rec.get(r) == "carried" for r in wide) and (ends or fits):
                    got.insert(0 if ends else len(got), ("same", wide, v))
            # print-fact: a total may stand one column to the right of its lines (an inner and an outer money column)
            a = v - 1
            if a >= 0 and V[v][1] is None and V[a][1] is None and val(T, a) is None:
                before = [r for r in rows[:j] if opens(r, j) or (is_tot(r) and val(r, v) is not None)]
                q = pos[before[-1]] if before else -1
                ms = [r for r in rows[q + 1:i] if not is_tot(r) and val(r, a) is not None]
                if ms and all(val(r, v) is None or rec.get(r) == "carried" for r in rows[q + 1:i] if not is_tot(r)):
                    got.append(("stepped", ms, a))
            if got:
                cands[(T, v)] = got
    for T in totals:
        i = pos[T]
        for v in range(len(V)):
            if (T, v) in cands or rec.get(T) != "total" or val(T, v) is None or (T, V[v][0]) in (skip or ()):
                continue
            grand = [r for r in rows[:i] if rec.get(r) == "total" and val(r, v) is not None]
            g = pos[grand[-1]] if grand else -1
            # print-fact: a figure in a total's column beside lines that stand one column to its left is a line of its own (a duty at a second rate)
            tots = [pos[r] for r in rows[g + 1:i] if is_tot(r) and val(r, v) is not None]
            stepped = {pos[t] for (t, v_), got in cands.items() if any(k == "stepped" for k, _, _ in got)}
            nxt = lambda r: next((x for x in tots if x > pos[r]), None)
            held = lambda r: nxt(r) is not None and any(k == "same" and r in ms for k, ms, _ in cands.get((rows[nxt(r)], v), []))
            tot = [r for r in rows[g + 1:i] if val(r, v) is not None
                   and (is_tot(r) or (rec.get(r) == "carried" and not held(r)) or nxt(r) is None or nxt(r) in stepped)]
            if len(tot) >= 2 and any(is_tot(r) for r in tot):
                cands[(T, v)] = [("totals", tot, v)]

    def measure(T, v, kind, ms, mv):
        t = val(T, v)
        vs = [val(r, mv) for r in ms]
        if t in (_HELD, _NOUNIT) or any(x in (_HELD, _NOUNIT) for x in vs):
            who = [T] * (t in (_HELD, _NOUNIT)) + [r for r, x in zip(ms, vs) if x in (_HELD, _NOUNIT)]
            return None, who
        return t, sum(vs)

    fam = {k: [0, 0] for k in _BLOCK_OF}
    chosen = {}
    for key, got in cands.items():
        res = [(k, ms, mv, measure(key[0], key[1], k, ms, mv)) for k, ms, mv in got]
        closing = [x for x in res if x[3][0] is not None and abs(x[3][0] - x[3][1]) < 1e-9]
        if closing:
            chosen[key] = closing[0]
            fam[closing[0][0]][0] += 1
            fam[closing[0][0]][1] += 1
        else:
            chosen[key] = res
    for key, res in list(chosen.items()):
        if isinstance(res, tuple):
            continue
        res.sort(key=lambda x: -fam[x[0]][0])
        chosen[key] = res[0]
        if res[0][3][0] is not None:
            fam[res[0][0]][1] += 1
    off = {(T, v): t - s for (T, v), (kind, ms, mv, (t, s)) in chosen.items() if kind != "totals" and t is not None}
    thru = {}
    for (T, v), (kind, ms, mv, (t, s)) in chosen.items():
        if kind == "totals" and t is not None and abs(t - s) >= 1e-9:
            thr = _through(t, s, [(m, off[(m, v)]) for m in ms if off.get((m, v))])
            if thr:
                thru[(T, v)] = thr
                fam["totals"][0] += 1
    out = []
    for (T, v), (kind, ms, mv, (t, s)) in chosen.items():
        c_, t_ = fam[kind]
        believed = c_ >= 2 and c_ / t_ >= 0.6
        R = subs[V[v][1]]["radix"].get(T) if V[v][1] else None
        rel = {"total": T, "members": ms, "axis": "rows", "of": _BLOCK_OF[kind], "at": V[v][0], "comparable": 0 if t is None else 1, "matches": 0,
               "bad": [], "near": [], "family": list(fam[kind]),
               "terms": {"total": [list(x) for x in terms(T, v)], "members": [list(x) for r in ms for x in terms(r, mv)]}}
        if kind != "totals" and ms:
            above = [r for r in rows[:pos[ms[0]]] if rec.get(r) in structure.HEADING or is_tot(r)]
            b = above[-1] if above else None
            within = [h for h in rows[pos[ms[0]]:pos[T]] if rec.get(h) in structure.HEADING]
            rel["bounded"] = {"by": b, "how": ("total" if b and is_tot(b) else (heads.get(b) or {}).get("how", "assumed") if b else "top"),
                              **({"passed": [{"row": h, "how": heads[h]["how"]} for h in within if h in heads]} if within else {})}
        if V[mv][0] != V[v][0]:
            rel["member_col"] = V[mv][0]
        if R:
            rel["radix"], rel["sub_col"] = R, V[v][1]
        if not believed:
            rel["unbelieved"] = "closes" if t is not None and abs(t - s) < 1e-9 else "not checked" if t is None else "does not close"
            rel["comparable"] = 0
            if t is not None and abs(t - s) >= 1e-9:
                rel["would"] = {"row": T, "col": V[v][0], "printed": t, "sum": s}
        elif t is None:
            rel["unchecked"] = s
        elif abs(t - s) < 1e-9:
            rel["matches"] = 1
        # print-fact: a total printed to fewer decimals than its lines is rounded
        elif not R and _places(raw(T, V[v][0])) < max(_places(raw(r, V[mv][0])) for r in ms) and abs(t - s) < 10 ** -_places(raw(T, V[v][0])):
            rel["near"].append({"row": T, "col": V[v][0], "printed": t, "sum": s})
        elif (T, v) in thru:
            thr = thru[(T, v)]
            rel["through"], rel["through_off"] = thr, sum(off[(m, v)] for m in thr)
            rel["near"].append({"row": T, "col": V[v][0], "printed": t, "sum": s})
        else:
            b = {"row": T, "col": V[v][0], "printed": t, "sum": s}
            if R:
                b.update(printed_text=compound_text(t, R), sum_text=compound_text(s, R), diff_text=compound_text(t - s, R))
            elif float(t).is_integer() and float(s).is_integer():
                like = raw(T, V[v][0]).strip()
                wr = lambda x: ("-" if x < 0 else "") + numfmt.regroup(str(abs(int(x))), like, fmt)
                b.update(printed_text=like, sum_text=wr(s), diff_text=wr(t - s))
            (rel["near"] if abs(t - s) <= max(tol[0], tol[1] * abs(t)) + 1e-9 else rel["bad"]).append(b)
        out.append(rel)
    return out


def _span_readings(st, rel, cols, grid, fmt, tol):
    spans = {r: ss for r, ss in st["spans"].items() if r in st["rows"]}
    readings, closes = [], []
    # a figure printed once for several lines: a span down rows (on its first line) or a held figure (where it is stored); each
    # (stored row, columns, anchor, the lines it is printed for)
    # (stored row, columns, anchor, the lines it is printed for, the lines it is taken over: a hold's terms, the TOTAUX line of its good)
    downs = [(r, list(sp["cols"]), sp["anchor"], ls, ls) for r, ss in spans.items() for sp in ss
             if sp.get("down") for ls in [[r] + [x for x in sp["down"] if x in st["rows"]]]]
    downs += [(h["row"], [h["col"]], h["col"], list(h["rows"]), list(h["terms"])) for h in (structure.holds(st) if st.get("holds") else [])]

    def val(r, c):
        return grid[r][cols.index(c)]

    def ok(t, ms):
        if t is None or t == 0 or sum(m is not None for m in ms) < min(2, len(ms)):
            return None
        d = abs(sum(m or 0 for m in ms) - t)
        return d < 1e-9 or d <= max(tol[0], tol[1] * abs(t)) + 1e-9

    def span_value(sp, r):
        return number(unglue_percent(st["rows"][r].get(sp["anchor"])), fmt)

    def agrees(t, ms, at):
        # a mean (a decade's mean column over its year columns) is the members' sum over their number, to the places printed
        if rel["of"] != "mean":
            return ok(t, ms)
        if t is None or t == 0 or len(ms) < 2 or any(m is None for m in ms):
            return None
        places = _last_place(st["rows"][at[0]].get(at[1]), t, fmt)
        return abs(sum(ms) / len(ms) - t) <= 0.5 * 10 ** -places + 1e-9

    if rel["axis"] == "rows" and rel["of"] != "mean":
        lines = [rel["total"]] + list(rel["members"])
        for r, dcols, _a, held, _terms in downs:
            if r in lines:
                readings.append({"row": r, "rows": held, "cols": [structure_text(dcols)], "once_down": True})
        cspans = {r: [x for x in ss if not x.get("down")] for r, ss in spans.items()}
        touched_cols = sorted({c for r in lines for sp in cspans.get(r, []) for c in sp["cols"]}, key=cols.index)
        for c in touched_cols:
            def reading(inside):
                def v(r):
                    sp = next((x for x in cspans.get(r, []) if c in x["cols"]), None)
                    return (span_value(sp, r) if inside else None) if sp else val(r, c)
                return ok(v(rel["total"]), [v(m) for m in rel["members"]])
            rows_in = [r for r in lines[1:] + lines[:1] if any(c in sp["cols"] for sp in cspans.get(r, []))]
            res = {"col": c, "rows": rows_in, "counted": reading(True), "not_counted": reading(False)}
            readings.append(res)
            bad = next((b for b in rel["bad"] if b["row"] == rel["total"] and b["col"] == c), None)
            if bad and res["not_counted"]:
                rel["bad"].remove(bad)
                closes.append({**bad, "reading": f"the spanned values not counted in {c}"})
    elif rel["axis"] == "columns":
        members = list(rel["members"])
        # print-fact: a value printed once for several lines (beside a brace) belongs to those lines together, not to one of them
        for r, dcols, anchor, lines, terms in downs:
            if not set(dcols) & set(members + [rel["total"]]):
                continue
            sp = {"cols": dcols, "anchor": anchor}

            def together(c):
                if c in sp["cols"]:
                    return span_value(sp, r)
                vs = [val(x, c) for x in terms]
                return None if all(v is None for v in vs) else sum(v or 0 for v in vs)
            verdict = agrees(together(rel["total"]), [together(m) for m in members], (r, anchor))
            readings.append({"row": r, "rows": lines, "cols": [structure_text(sp["cols"])], "together": verdict})
            bads = [b for b in rel["bad"] if b["row"] in lines]
            for b in bads:
                rel["bad"].remove(b)
            if verdict is False:
                t, ms = together(rel["total"]), [together(m) for m in members]
                s = sum(m or 0 for m in ms)
                rel["bad"].append({"row": r, "col": rel["total"], "printed": t, "sum": round(s / len(ms), 3) if rel["of"] == "mean" else s,
                                   "over": lines, **({"terms": terms} if terms != lines else {})})
            elif bads:
                closes.extend({**b, "reading": f"the value printed once for {lines[0]}..{lines[-1]}, "
                               + ("compared with those lines together" if verdict else "not comparable line by line")} for b in bads)
        for r, ss in spans.items():
            ss = [sp for sp in ss if not sp.get("down")]
            touch = [sp for sp in ss if set(sp["cols"]) & set(members + [rel["total"]])]
            if not touch:
                continue
            def v(c, spread):
                sp = next((x for x in touch if c in x["cols"]), None)
                if sp and spread:
                    return span_value(sp, r)
                return val(r, c)
            once, spread = ok(v(rel["total"], False), [v(m, False) for m in members]), ok(v(rel["total"], True), [v(m, True) for m in members])
            inside = {c for sp in touch for c in sp["cols"]}
            if once is None and set(members) <= inside and rel["total"] not in inside:
                t, sv = val(r, rel["total"]), [span_value(sp, r) for sp in touch]
                once = None if t is None or None in sv else abs(sum(sv) - t) <= max(tol[0], tol[1] * abs(t)) + 1e-9
            # print-fact: a value may be printed across a column that adds and one that does not (a count centred over a count and an average)
            rest = [m for m in members if m not in inside]
            left_out = ok(val(r, rel["total"]), [val(r, m) for m in rest]) if rest and rel["total"] not in inside else None
            readings.append({"row": r, "cols": [structure_text(sp["cols"]) for sp in touch], "once": once, "each_column": spread,
                             "not_counted": left_out})
            bad = next((b for b in rel["bad"] if b["row"] == r), None)
            if bad and spread and not once:
                rel["bad"].remove(bad)
                closes.append({**bad, "reading": "the spanned value counted in each column it covers"})
            elif bad and once:
                rel["bad"].remove(bad)
                closes.append({**bad, "reading": "the spanned value counted once"})
            elif bad and left_out:
                rel["bad"].remove(bad)
                closes.append({**bad, "reading": "the spanned value not counted in this line"})
    if readings:
        rel["span_readings"] = readings
    if closes:
        rel["span_closes"] = closes


def structure_text(cols):
    return cols[0] if len(cols) == 1 else f"{cols[0]}..{cols[-1]}"


def span_reading_text(rel) -> list[str]:
    out = []
    word = lambda x: "closes" if x else "fails" if x is False else "cannot be compared"
    for r in rel.get("span_readings", []):
        if "together" in r or "once_down" in r:
            lines = f"{r['rows'][0]}..{r['rows'][-1]}"
            if "once_down" in r:
                out.append(f"span: {', '.join(r['cols'])} printed once for {lines}: counted once down the rows")
            else:
                out.append(f"span: {', '.join(r['cols'])} printed once for {lines}: compared with those lines together, "
                           + ("closes" if r["together"] else "fails" if r["together"] is False else "cannot be compared"))
            continue
        if "col" in r:
            rows = ", ".join(r["rows"][:6]) + (" …" if len(r["rows"]) > 6 else "")
            if r["counted"] and r["not_counted"]:
                verdict = "closes either way"
            elif r["counted"] and r["not_counted"] is None:
                verdict = "closes counting the spanned values in this column (without them nothing is left to compare)"
            elif r["counted"]:
                verdict = "closes only when the spanned values count in this column"
            elif r["not_counted"]:
                verdict = "closes only when the spanned values do not count in this column"
            else:
                verdict = f"counted: {word(r['counted'])}; not counted: {word(r['not_counted'])}"
            out.append(f"span: {r['col']} (spanned values in {rows}): {verdict}")
        else:
            verdict = ("closes either way" if r["once"] and r["each_column"] else "closes counting it once" if r["once"]
                       else "closes counting it in each column it covers" if r["each_column"]
                       else "closes only when it is not counted in this line" if r.get("not_counted")
                       else f"once: {word(r['once'])}; in each column: {word(r['each_column'])}; not counted: {word(r.get('not_counted'))}")
            out.append(f"span: {r['row']} ({', '.join(r['cols'])}): {verdict}")
    return out


def shape_odd(st: dict, min_block: int = 5, share: float = 0.8) -> list[dict]:
    cols = [c["id"] for c in st["columns"]][1:]
    out, block = [], []
    cov, rec = _covered(st), _recorded(st)

    def close():
        counts = [n for _, n in block]
        if len(block) >= min_block:
            usual = max(set(counts), key=counts.count)
            if counts.count(usual) / len(block) >= share:
                # print-fact: a dropped column or two merged lines move a line's count of cells by one or two
                pats = [tuple(c for c in cols if str(st["rows"][r].get(c) or "").strip() or (r, c) in cov) for r, n in block if n == usual]
                common = max(set(pats), key=pats.count) if pats else ()
                out.extend({"row": r, "filled": n, "usual": usual, "block": len(block), "usual_cols": list(common),
                            "cols": [c for c in cols if str(st["rows"][r].get(c) or "").strip() or (r, c) in cov]}
                           for r, n in block if n != usual and abs(n - usual) <= 2)
        block.clear()
    for rid, cells in st["rows"].items():
        n = sum(1 for c in cols if str(cells.get(c) or "").strip() or (rid, c) in cov)
        # print-fact: a total, and a line carried from the page before, may print more figures than the lines of their block
        if rec.get(rid) in ("total", "subtotal", "carried"):
            continue
        if n == 0 or (n == 1 and len(cols) > 3) or rec.get(rid) in ("section", "item", *NOT_DATA):
            close()
        else:
            block.append((rid, n))
    close()
    return out


def shape_text(st: dict, o: dict) -> str:
    name = {c["id"]: (c.get("name") or c["id"]) for c in st["columns"]}
    for h in sorted(st.get("header") or [], key=lambda h: -len(h.get("cols") or [])):
        if len(h.get("cols") or []) == 1 and str(h.get("text") or "").strip():
            name[h["cols"][0]] = re.sub(r"\s+", " ", str(h["text"])).strip().rstrip(".")
    say = lambda ids: ", ".join(f"‘{name.get(c, c)}’" for c in ids)
    here, around = o.get("cols") or [], o.get("usual_cols") or []
    more = [c for c in here if c not in around]
    less = [c for c in around if c not in here]
    diff = "; ".join(x for x in (f"it also has {say(more)}" if more else "", f"it lacks {say(less)}" if less else "") if x)
    return (f"This line has figures in {o['filled']} columns where the {o['block']} lines around it have {o['usual']}"
            + (f" ({say(around)})" if around else "") + (f": {diff}" if diff else "") + ". "
            "If it is a total, or a line carried over from another page, that is its kind of line: record it as such and this is "
            "settled. Otherwise look at the print: two lines may have been merged or split, or a column lost (sums cannot see this).")


def periodic_gaps(st: dict, min_gaps: int = 3) -> list[dict]:
    cols = [c["id"] for c in st["columns"]][1:]
    cov, rec = _covered(st), _recorded(st)
    rows = [(rid, {c: (v if (rid, c) not in cov else "span") for c, v in cells.items()}) for rid, cells in st["rows"].items()
            if sum(1 for c in cols if str(cells.get(c) or "").strip() or (rid, c) in cov) * 2 >= len(cols) - 1 and len(cols) > 2
            and rec.get(rid) not in ("section", "item", *NOT_DATA)]
    out = []
    if len(rows) < 3 * min_gaps:
        return out
    for c in cols:
        gaps = [i for i, (_, cells) in enumerate(rows) if not str(cells.get(c) or "").strip()]
        if len(gaps) < min_gaps or len(gaps) * 2 > len(rows):
            continue
        steps = {b - a for a, b in zip(gaps, gaps[1:])}
        if len(steps) == 1 and (k := steps.pop()) >= 2 and len(rows) >= k * len(gaps) - k:
            out.append({"col": c, "rows": [rows[i][0] for i in gaps], "every": k, "of": len(rows)})
    return out


def merged_columns(st: dict, min_rows: int = 3, share: float = 0.5) -> list[dict]:
    # print-fact: columns printed without rules are read as one, with several figures set apart by space in each cell
    from .pin import figures_of
    out = []
    kept = st.get("kept_columns") or {}
    for c in [c["id"] for c in st["columns"]][1:]:
        filled, multi = 0, []
        for rid, cells in st["rows"].items():
            v = str(cells.get(c) or "").strip()
            if not v:
                continue
            filled += 1
            n = len(figures_of(v))
            if n > 1:
                multi.append((rid, n))
        if len(multi) >= min_rows and len(multi) >= share * filled:
            ks = [n for _, n in multi]
            out.append({"col": c, "lines": len(multi), "filled": filled, "k": max(set(ks), key=ks.count), "rows": [r for r, _ in multi],
                        "kept": kept.get(c)})
    return out


def empty_columns(st: dict, min_rows: int = 5) -> list[str]:
    cols = [c["id"] for c in st["columns"]][1:]
    rows = list(st["rows"].values())
    if len(rows) < min_rows or len(cols) < 2:
        return []
    cov = _covered(st)
    filled = {c: sum(1 for rid, r in st["rows"].items() if str(r.get(c) or "").strip() or (rid, c) in cov) for c in cols}
    if max(filled.values()) < len(rows) / 2:
        return []
    return [c for c in cols if filled[c] == 0]


# print-fact: a brace that groups lines under a label printed beside it gives each line that label
# print-fact: a reader may keep a brace as a character in the label
# print-fact: a reader may drop a brace's label on the lines below its first
# print-fact: a reader may read a figure printed once beside a brace with the brace in its cell
_PAIRED = re.compile(r"[\^_]?\{[^{}\s]*\}")
_BRACE = re.compile(r"(?:^|(?<=\s))[{}]|[{}](?=\s|$)")
_KEYLIKE = re.compile(r"^[^\W\d_]{1,2}\)|^\d{1,2}\)")


def printed_brace(v) -> bool:
    s = str(v or "").strip()
    if not s or s.startswith(("{'", '{"')):
        return False
    return bool(_BRACE.search(_PAIRED.sub("", s)))


def _brace_parts(label: str) -> tuple[str, str]:
    before, after = (re.split(r"\s*[{}]\s*", label, maxsplit=1) + [""])[:2]
    parent = re.sub(r"(?:\s*\.)+\s*$", "", before).strip()
    return parent, after.strip()


def _fold(s: str) -> str:
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch)).casefold()


def _first_word(s: str) -> str:
    m = re.search(r"[^\W\d_]{2,}", s)
    return _fold(m.group(0)) if m else ""


def _child_like(label: str, child: str) -> bool:
    label, child = label.strip(), child.strip()
    if not label or not child:
        return False
    if _KEYLIKE.match(child):
        return bool(_KEYLIKE.match(label))
    return label[:1].islower() and child[:1].islower()


def brace_cells(st: dict, fmt=None, window: int = 6) -> list[dict]:
    if st.get("kind") not in (None, "table") or not st.get("columns"):
        return []
    rows = list(st["rows"].items())
    cols = [c["id"] for c in st["columns"]]
    words = {c for c in cols if _carries_words(st, c, fmt)} or {cols[0]}
    out, seen = [], set()

    def add(rid, col, kind, text, parent=None):
        if (rid, col) not in seen:
            seen.add((rid, col))
            out.append({"row": rid, "col": col, "kind": kind, "text": text, "parent": parent})
    for i, (rid, cells) in enumerate(rows):
        for c in cols:
            v = str(cells.get(c) or "")
            if not printed_brace(v):
                continue
            if c not in words:
                add(rid, c, "figure", v)
                continue
            parent, child = _brace_parts(v)
            add(rid, c, "label", v, parent or None)
            if not parent or not child:
                continue
            for rj, cj in rows[i + 1:i + 1 + window]:
                lab = str(cj.get(c) or "").strip()
                if not lab or printed_brace(lab):
                    break
                if _first_word(parent) and _first_word(lab) == _first_word(parent):
                    continue
                if _child_like(lab, child):
                    add(rj, c, "child", lab, parent)
                    continue
                break
    for g in (st.get("gathers") or {}).values():
        lab0 = g.get("label") or {}
        if lab0.get("place") != "each":
            continue
        word = _first_word(lab0.get("text") or "")
        for rid in g.get("rows") or []:
            lab = str((st["rows"].get(rid) or {}).get(lab0.get("col")) or "")
            if rid in st["rows"] and word and _first_word(lab) != word and word not in _fold(lab):
                add(rid, lab0["col"], "child", lab, lab0.get("text"))
    return out


def brace_text(f: dict) -> str:
    if f["kind"] == "figure":
        return (f"This figure was read with a brace in it ('{f['text']}'): the print sets one figure beside a brace for the lines it groups. "
                "Write the figure without the brace, once, on the first of those lines (the lines below blank), and record it as printed "
                "for those lines together (dig-a span … --down LAST).")
    if f["kind"] == "child":
        return (f"This line reads '{f['text']}' alone, but the print groups it with a brace under '{f['parent']}': a brace gives each line it "
                f"encloses the label beside it, so it reads '{f['parent']} {f['text']}'. Write the label whole and keep the group "
                "(dig-a brace).")
    p = f.get("parent")
    return (f"This label holds a brace as a character ('{f['text']}'). A brace that groups lines under a label gives each line that label: "
            + (f"write '{p} …' whole on each line it encloses" if p else "write each enclosed line with the label printed beside the brace")
            + ", without the brace, and keep the group (dig-a brace REF/rFIRST --through rLAST --label …).")


_DASHES = {"", "-", "—", "–", "‒", "−", "_", "--", "- -", "—.—", "-.-"}
_NO_FIGURE = {"x", "X", "×", "..", "...", "…", "„", "»", "id.", "do."}
_COMPARE = {"=": "==", "==": "==", ">=": ">=", "<=": "<=", ">": ">", "<": "<"}
_FUNCS = ("mean", "sum", "min", "max")
_OPS = {"+", "-", "*", "/", "(", ")", ",", "..."}


class _Blank(float):
    pass


# print-fact: '...' in a cell states that no figure was given
class _Dots(_Blank):
    pass


def _ident_mean(*v):
    v = [x for x in v if not isinstance(x, _Blank)]
    return sum(v) / len(v) if v else _Blank(0.0)


_ENV = {"mean": _ident_mean, "sum": lambda *v: sum(v),
        "min": lambda *v: min([x for x in v if not isinstance(x, _Blank)] or [0.0]),
        "max": lambda *v: max([x for x in v if not isinstance(x, _Blank)] or [0.0])}


def cell_value(s, fmt=None):
    t = (s or "").strip()
    if numfmt.coerce(fmt).parens and numfmt.PARENTHESIZED.fullmatch(t):
        n = number(t, fmt)
        if n is not None:
            return float(n)
    # print-fact: a footnote key may be printed before a figure
    t = re.sub(r"^\(\d{1,2}\)\s*|^\d{1,2}\)\s+|^[a-z]\)\s*|^[⁽(]?[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,2}(?:,[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,2})*[⁾)]?\s*(?=[-−(]?\d)|^\^[^^\s]{1,12}\^\s*(?=[-−(]?\d)|(?<=\d)\s*\^[^^\s]{1,12}\^$", "", t)
    if t in _DASHES:
        return _Blank(0.0)
    if t in ("..", "...", "…", ". . .", "....") or re.fullmatch(r"\.{2,}|…+", t):
        return _Dots(0.0)
    if "?" in t or t in _NO_FIGURE:
        return None
    n = number(t, fmt)
    return None if n is None else float(n)


def _tokens(expr: str) -> list[str]:
    toks = re.findall(r">=|<=|==|=|<|>|\.\.\.|…|[-+*/(),]|[^\s\-+*/(),=<>]+", expr)
    return ["..." if t == "…" else t for t in toks]


def _expand(toks: list[str], order: list[str]) -> list[str]:
    out, depth = [], []
    for i, t in enumerate(toks):
        if t == "(":
            depth.append(i > 0 and toks[i - 1] in _FUNCS)
        elif t == ")" and depth:
            depth.pop()
        if t != "...":
            out.append(t)
            continue
        left = next((x for x in reversed(toks[:i]) if x in order), None)
        right = next((x for x in toks[i + 1:] if x in order), None)
        if left is None or right is None or order.index(right) <= order.index(left):
            raise ValueError("'...' must stand between two names of the table, the first before the second (c01 + ... + c19)")
        mid = order[order.index(left) + 1:order.index(right)]
        if toks[i - 1] not in order:
            sep = toks[i - 1]
            if not mid:
                out.pop()
                continue
            for k, m in enumerate(mid):
                out += ([sep] if k else []) + [m]
        else:
            sep = "," if depth and depth[-1] else "+"
            for m in mid:
                out += [sep, m]
            out.append(sep)
    return out


def parse_identity(expr: str, row_ids: list[str], col_ids: list[str]) -> dict:
    import ast
    toks = _tokens(expr)
    names = [t for i, t in enumerate(toks) if t not in _COMPARE and t not in _OPS and not re.fullmatch(r"\d+(\.\d+)?", t)
             and not (t in _FUNCS and i + 1 < len(toks) and toks[i + 1] == "(")]
    if not names:
        raise ValueError(f"no names of lines or columns in '{expr}'")
    if all(n in row_ids for n in names) and not all(n in col_ids for n in names):
        mode, order = "rows", row_ids
    else:
        mode, order = "columns", col_ids
        missing = [n for n in names if n not in col_ids]
        if missing:
            raise ValueError(f"no column {', '.join(map(repr, missing))}; columns: {', '.join(col_ids)}"
                             + (f"; lines are {row_ids[0]}..{row_ids[-1]}" if row_ids else ""))
    toks = _expand(toks, order)
    used, src = [], []
    for i, t in enumerate(toks):
        if t in _COMPARE:
            src.append(_COMPARE[t])
        elif t in order and not (t in _FUNCS and i + 1 < len(toks) and toks[i + 1] == "("):
            if t not in used:
                used.append(t)
            src.append(f"_v{used.index(t)}")
        else:
            src.append(t)
    tree = ast.parse(" ".join(src), mode="eval")
    ok = (ast.Expression, ast.Compare, ast.BinOp, ast.UnaryOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.USub, ast.UAdd,
          ast.Constant, ast.Name, ast.Call, ast.Load, ast.Eq, ast.GtE, ast.LtE, ast.Gt, ast.Lt)
    for node in ast.walk(tree):
        if not isinstance(node, ok) or (isinstance(node, ast.Name) and not (node.id in _FUNCS or re.fullmatch(r"_v\d+", node.id))) \
                or (isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name) or node.keywords)):
            raise ValueError(f"cannot read '{expr}': use names, numbers, + - * / ( ), mean/sum/min/max and = >= <=")
    if not isinstance(tree.body, ast.Compare):
        raise ValueError(f"'{expr}' compares nothing: write 'total = a + b' (or >=, <=)")
    sides = [compile(ast.Expression(n), "<identity>", "eval") for n in [tree.body.left] + tree.body.comparators]
    texts = [s.strip() for s in re.split(r">=|<=|==|=|<|>", expr)]
    ops = [type(o).__name__ for o in tree.body.ops]
    return {"expr": expr, "mode": mode, "names": used, "sides": sides, "texts": texts, "ops": ops}


def _ident_holds(op, d, tol):
    return {"Eq": abs(d) <= tol, "GtE": d >= -tol, "LtE": d <= tol, "Gt": d > -tol, "Lt": d < tol}[op]


def check_identity(st: dict, expr: str, fmt=None, tol=(0.0, 0.0), rows: list[str] | None = None,
                   cols: list[str] | None = None) -> dict:
    col_ids = [c["id"] for c in st["columns"]]
    row_ids = list(st["rows"])
    p = parse_identity(expr, row_ids, col_ids)
    if p["mode"] == "columns":
        units = [(r, {n: st["rows"][r].get(n) for n in p["names"]}) for r in (rows or row_ids)]
    else:
        units = [(c, {n: st["rows"][n].get(c) for n in p["names"]}) for c in (cols or value_columns(st, fmt))]
    out = {"mode": p["mode"], "expr": expr, "checked": 0, "unknown": 0, "bad": []}
    for key, cells in units:
        vals = [cell_value(cells[n], fmt) for n in p["names"]]
        if all(isinstance(v, _Blank) for v in vals):
            continue
        if p["mode"] == "rows" and all(v is None or isinstance(v, _Blank) for v in vals):
            continue
        if None in vals:
            out["unknown"] += 1
            continue
        env = dict(_ENV, **{f"_v{i}": v for i, v in enumerate(vals)})
        try:
            sides = [float(eval(s, {"__builtins__": {}}, env)) for s in p["sides"]]
        except (ZeroDivisionError, ValueError, TypeError):
            out["unknown"] += 1
            continue
        out["checked"] += 1
        for k, op in enumerate(p["ops"]):
            L, R = sides[k], sides[k + 1]
            d = L - R
            if not _ident_holds(op, d, tol[0] + tol[1] * max(abs(L), abs(R)) + 1e-9):
                if any(isinstance(v, _Dots) for v in vals):
                    out["checked"] -= 1
                    out["unknown"] += 1
                    break
                row, col = (key, p["names"][0]) if p["mode"] == "columns" else (p["names"][0], key)
                text = (st["rows"][row].get(col_ids[0]) or "").strip() or \
                    next((v for c in col_ids if (v := (st["rows"][row].get(c) or "").strip()) and cell_value(v, fmt) is None), "")
                out["bad"].append({"row": row, "col": col, "label": text,
                                   "left": L, "right": R, "diff": d, "op": op, "texts": (p["texts"][k], p["texts"][k + 1])})
                break
    return out


_PCT_HEAD = re.compile(r"%|percent|procent|pour\s*cent|p\.\s*c\.|toe-? of afneming|increase|decrease|accroissement|augmentation|diminution", re.I)


def _decimals(s: str) -> int | None:
    t = re.sub(r"[\s  +\-−–]", "", s or "")
    m = re.fullmatch(r"\d+(?:[.,](\d+|[—_\-]+))?%?", t)
    if not m:
        return None
    return len(m.group(1)) if m.group(1) and m.group(1)[0].isdigit() else 0


def percent_relations(st: dict, fmt=None, min_share: float = 0.8) -> list[dict]:
    cols = [c["id"] for c in st["columns"]]
    rows = [r for r in st["rows"] if (st.get("roles") or {}).get(r, {}).get("role") not in NOT_DATA]
    names = {c["id"]: (c.get("name") or c["id"]) for c in st["columns"]}
    heads: dict[str, str] = {}
    for h in st.get("header") or []:
        for c in h.get("cols", []):
            heads[c] = heads.get(c, "") + " " + str(h.get("text", ""))
    pct = [c for c in cols[1:] if _PCT_HEAD.search(names[c] + " " + heads.get(c, "")) or re.search(r"(^|_)p(ct)?\d*$|pct|perc", c)]
    if not pct:
        return []
    val = {(r, c): number(st["rows"][r].get(c), fmt) for r in rows for c in cols[1:]}
    figs = [c for c in cols[1:] if c not in pct and sum(val[(r, c)] is not None for r in rows) >= 3]
    totals = [r for r in rows if (st.get("roles") or {}).get(r, {}).get("role") == "total"]
    out = []
    for p in pct:
        dec = [d for d in (_decimals(st["rows"][r].get(p)) for r in rows) if d is not None]
        if len(dec) < 3:
            continue
        unit = 10.0 ** -max(dec)
        cands = []
        for a in figs:
            for b in figs:
                if a == b:
                    continue
                cands.append(("change", a, b, lambda r, a=a, b=b: (100.0 * (val[(r, a)] - val[(r, b)]) / val[(r, b)]) if val[(r, a)] is not None and val[(r, b)] else None))
                cands.append(("share", a, b, lambda r, a=a, b=b: (100.0 * val[(r, a)] / val[(r, b)]) if val[(r, a)] is not None and val[(r, b)] else None))
            for t in totals:
                cands.append(("share of line", a, t, lambda r, a=a, t=t: (100.0 * val[(r, a)] / val[(t, a)]) if val[(r, a)] is not None and val[(t, a)] else None))
        best = None
        for kind, a, b, f in cands:
            m, comp, bad = 0, 0, []
            for r in rows:
                pv, cv = val[(r, p)], f(r)
                if pv is None or cv is None:
                    continue
                comp += 1
                d = abs(abs(pv) - abs(cv)) if kind != "change" else abs(pv - cv)
                # print-fact: a printed percentage may be cut rather than rounded, one unit of its last decimal off
                if d <= 1.01 * unit:
                    m += 1
                else:
                    bad.append({"row": r, "col": p, "printed": pv, "sum": round(cv, max(dec))})
            if m >= 3 and m >= min_share * comp:
                dist = abs(cols.index(a) - cols.index(p)) + (abs(cols.index(b) - cols.index(p)) if b in cols else 0)
                key = (m, -len(bad), -dist)
                if best is None or key > best[0]:
                    best = (key, {"axis": "columns", "total": p, "of": "percent", "kind": kind, "members": [a, b], "matches": m,
                                  "comparable": comp, "bad": bad, "near": []})
        if best:
            out.append(best[1])
    return out


_FRAC = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3}
_RATE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)?\s*([½¼¾⅓⅔]|\d/\d)?\s*(?:%|por\s*%|p\.?\s*%|per\s*cent\.?|p\.?\s*c\.?|pour\s*cent|pct\.?)\s*%?\s*$", re.I)


def rate_of(text) -> float | None:
    m = _RATE.match(str(text or ""))
    if not m or not (m.group(1) or m.group(2)):
        return None
    f = m.group(2)
    part = _FRAC.get(f, (int(f[0]) / int(f[2]) if f and "/" in f and int(f[2]) else 0.0)) if f else 0.0
    return (float((m.group(1) or "0").replace(",", ".")) + part) / 100


def rate_relations(st: dict, fmt=None, repeated: dict | None = None, min_rows: int = 3, share: float = 0.6) -> list[dict]:
    if st.get("kind") != "table":
        return []
    rep = repeated or {}
    cols = [c["id"] for c in st["columns"]]
    text = lambda r, c: (rep.get((r, c)) or {}).get("value") or st["rows"][r].get(c)
    order = list(st["rows"])
    out = []
    for rc in cols:
        rates = {r: rate_of(text(r, rc)) for r in st["rows"]}
        rates = {r: v for r, v in rates.items() if v}
        if len(rates) < min_rows:
            continue
        num = {c: {r: number(st["rows"][r].get(c), fmt) for r in rates if "?" not in str(st["rows"][r].get(c) or "")} for c in cols if c != rc}
        for a in num:
            for b in num:
                if a == b:
                    continue
                rows = []
                for r, rate in rates.items():
                    x, y = num[a].get(r), num[b].get(r)
                    if x is None or not x:
                        continue
                    if y is None:
                        if "?" in str(st["rows"][r].get(b) or ""):
                            rows.append({"row": r, "rate": rate, "expected": x * rate, "printed": None, "off": 0.0, "held": True})
                        continue
                    # print-fact: a base may be printed once for several lines, each with its own rate and duty
                    k = order.index(r)
                    nxt = order[k + 1] if k + 1 < len(order) else None
                    prv = order[k - 1] if k else None
                    cont = lambda q: q is not None and q in rates and not str(st["rows"][q].get(a) or "").strip() and str(st["rows"][q].get(b) or "").strip()
                    exp = x * rate
                    rows.append({"row": r, "rate": rate, "expected": exp, "printed": y, "off": y - exp, **({"several": True} if cont(nxt) or cont(prv) else {})})
                rows_all, rows = rows, [w for w in rows if not w.get("held") and not w.get("several")]
                # print-fact: a duty is printed as the base times the rate, rounded or cut
                ok = [w for w in rows if abs(w["off"]) <= 1.0000001]
                if len(ok) >= min_rows and len(ok) >= share * len(rows):
                    out.append({"rate_col": rc, "base": a, "col": b, "rows": rows, "holds": len(ok), "of": len(rows),
                                "held": [w for w in rows_all if w.get("held")], "bad": [w for w in rows if abs(w["off"]) > 1.0000001]})
    return out


_PURE_FIG_RX = re.compile(r"^[+\-–—−]?\d[\d\s.,]*%?$")
_NUM_COL_NAME_RX = re.compile(r"^(key|no|num|number|id|page|year|date|code|ref|rank)\b", re.I)


def figure_in_text_column(st: dict) -> list[dict]:
    """Find stray pure figures inside columns that overwhelmingly hold alphabetic text."""
    if st.get("kind") != "table":
        return []
    out: list[dict] = []
    for c in st.get("columns") or []:
        cid = c["id"]
        if _NUM_COL_NAME_RX.match(cid) or _NUM_COL_NAME_RX.match(str(c.get("name") or "")):
            continue
        vals = [(rid, str(cells.get(cid) or "").strip()) for rid, cells in st["rows"].items()]
        filled = [(rid, v) for rid, v in vals if v]
        if len(filled) < 6:
            continue
        alpha = sum(1 for _, v in filled if any(ch.isalpha() for ch in v))
        figs = [(rid, v) for rid, v in filled if _PURE_FIG_RX.fullmatch(v)]
        if alpha / len(filled) >= 0.85 and 0 < len(figs) / len(filled) <= 0.12:
            for rid, v in figs:
                out.append({"row": rid, "col": cid, "val": v})
    return out
