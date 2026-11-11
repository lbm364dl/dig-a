"""Compare a folio export of a crop table with an independent transcription of the same table
(one workbook per table, sheets area / production / yield, rows = countries, columns = periods),
cell by cell. Lines are matched by country name in printed order; a value that differs is a place
where one of the two transcriptions is wrong. Nothing is written to the library.

  python tools/compare_with_workbook.py EXPORT.csv WORKBOOK.xlsx
"""
import csv, difflib, re, sys, unicodedata
import openpyxl

SAMPLE = 0.05


QUALIFIERS = r"\b(french|british|dutch|netherlands|portuguese|belgian|italian|spanish|japanese|anglo|egyptian|ex|the|of|and|native|natives|colony|province|protectorate|mandate|mand|fr|br|terr|territory|territories|island|islands|is)\b"


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"\(?\b[0-9a-z]{1,2}\)|[*§$†]", " ", s)
    return re.sub(r"[^a-z]+", " ", s).strip()


def core(s):
    """A country name without the qualifiers two transcriptions spell differently ('French Equatorial Africa' / 'Afr. équat. fr.')."""
    return re.sub(r"\s+", " ", re.sub(QUALIFIERS, " ", norm(s))).strip()


def num(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return round(float(v), 3)
    t = re.sub(r"[()\s]", "", str(v))
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")
    t = t.replace(",", ".")
    try:
        return round(float(t), 3)
    except ValueError:
        return None


def main(export, workbook, flag=False, by=None):
    ours = {}
    for r in csv.DictReader(open(export, encoding="utf-8")):
        hemi = "southern" if re.search(r"sud|south", r["hemisphere"], re.I) else "northern"
        ours.setdefault((r["variable"], hemi), {}).setdefault((r.get("spread", ""), r["line_no"], norm(r["line_en"]) or norm(r["line_fr"])), {})[r["period_no"]] = (num(r["value_printed"]), r["value_printed"], r["ref"])
    wb = openpyxl.load_workbook(workbook, read_only=True, data_only=True)
    same = diff = only_theirs = only_ours = 0
    shown, to_flag, agreed, missing_lines = [], [], [], []
    for ws in wb.worksheets:
        var = ws.title.strip().lower()
        rows = list(ws.iter_rows(values_only=True))
        head = rows[0]
        periods = [i for i, h in enumerate(head) if i >= 5 and h is not None]
        theirs = {}
        for r in rows[1:]:
            if r and r[2]:
                hemi = "southern" if str(r[0] or "").startswith("south") else "northern"
                theirs.setdefault(hemi, []).append((norm(r[2]), r))
        for hemi, lines in theirs.items():
            mine = ours.get((var, hemi), {})
            keys = sorted(mine, key=lambda k: (k[0], int(k[1]) if str(k[1]).isdigit() else 0))   # printed order
            used = set()
            last = -1                     # a match must come after the previous one: printed order, so a repeated name ('total') pairs with the right line
            for name, r in lines:
                cands = [(i, k) for i, k in enumerate(keys) if k not in used and i > last]
                hit = next(((i, k) for i, k in cands if k[-1] == name), None)
                if hit is None:
                    hit = next(((i, k) for i, k in cands if core(k[-1]) and core(k[-1]) == core(name)), None)
                if hit is None:
                    close = difflib.get_close_matches(core(name), [core(k[-1]) for _, k in cands], 1, 0.8)
                    hit = next(((i, k) for i, k in cands if close and core(k[-1]) == close[0]), None)
                if hit is not None:
                    last, hit = hit
                else:
                    hit = None
                if hit is None:
                    k = sum(1 for i in periods if r[i] is not None)
                    only_theirs += k
                    if k:
                        missing_lines.append(f"  only in the workbook: {var} {hemi} {r[2]!s}: " + ", ".join(f"{head[i]}={r[i]}" for i in periods if r[i] is not None))
                    continue
                used.add(hit)
                cells = mine[hit]
                for j, i in enumerate(periods, start=1):
                    t = num(r[i])
                    o = cells.get(str(j))
                    if t is None and (o is None or o[0] is None):
                        continue
                    if o is None or o[0] is None:
                        only_theirs += 1
                    elif t is None:
                        only_ours += 1
                    elif abs(t - o[0]) < 1e-6 or re.sub(r"\D", "", str(o[1])).lstrip("0") == re.sub(r"\D", "", str(r[i])).split(".")[0].lstrip("0") and "," in str(o[1]):
                        # the workbook dropped a printed decimal comma (124 for 12,4): the same figure
                        same += 1
                        agreed.append(o[2])
                    else:
                        diff += 1
                        shown.append(f"  {var:10} {hemi[:5]} {name[:24]:24} {str(head[i]):>10}: theirs {r[i]!s:>9}  ours {o[1]:>9}   {o[2]}")
                        if flag:
                            to_flag.append((o[2], f"an independent transcription (workbook {workbook.rsplit('/', 1)[-1]}) has {r[i]!s} here"))
                for j, i in enumerate(periods, start=1):     # the workbook's figures for this line that folio has no cell for
                    pass
    print(f"{same} cells agree, {diff} differ, {only_theirs} only in the workbook, {only_ours} only in folio")
    print("\n".join(shown))
    print("\n".join(missing_lines[:200]))
    if flag:
        import subprocess
        raised = 0
        for ref, why in to_flag:
            done = subprocess.run(["/home/usuario/folio/.venv/bin/folio", "flag", re.sub(r"@\d+", "", ref), "--reason", why,
                                   "--found-by", "workbook:alvaro", "--by", by or "compare_with_workbook"], capture_output=True, text=True)
            raised += done.returncode == 0 and "raised" in done.stdout
        print(f"{raised} doubts raised on folio cells where the workbook disagrees; settle them by looking at the page")
        # a random sample of the cells where the two AGREE, chosen here, not by the agent: looked at like any doubt.
        # One of them found wrong means agreement can no longer be trusted for this book (method/experiments.toml).
        import random
        rng = random.Random(export)
        n = max(10, round(SAMPLE * len(agreed)))
        sample = rng.sample(agreed, min(n, len(agreed)))
        raised = 0
        for ref in sample:
            done = subprocess.run(["/home/usuario/folio/.venv/bin/folio", "flag", re.sub(r"@\d+", "", ref), "--found-by", "sample:agreement",
                                   "--reason", "random sample of cells where folio and an independent transcription agree: look at the page and confirm (or fix, and report it: agreement is then not to be trusted for this book)",
                                   "--by", by or "compare_with_workbook"], capture_output=True, text=True)
            raised += done.returncode == 0 and "raised" in done.stdout
        print(f"{raised} of {len(agreed)} agreeing cells sampled at random ({SAMPLE:.0%}, at least 10) and raised as doubts to look at")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("export"); ap.add_argument("workbook")
    ap.add_argument("--flag", action="store_true", help="raise a doubt on every folio cell the workbook disagrees with")
    ap.add_argument("--by")
    a = ap.parse_args()
    main(a.export, a.workbook, a.flag, a.by)
