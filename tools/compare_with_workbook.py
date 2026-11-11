"""Compare a folio export of a crop table with an independent transcription of the same table
(one workbook per table, sheets area / production / yield, rows = countries, columns = periods),
cell by cell. Lines are matched by country name in printed order; a value that differs is a place
where one of the two transcriptions is wrong. Nothing is written to the library.

  python tools/compare_with_workbook.py EXPORT.csv WORKBOOK.xlsx
"""
import csv, difflib, re, sys, unicodedata
import openpyxl


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"\(?\b[0-9a-z]{1,2}\)|[*§$†]", " ", s)
    return re.sub(r"[^a-z]+", " ", s).strip()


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


def main(export, workbook):
    ours = {}
    for r in csv.DictReader(open(export, encoding="utf-8")):
        hemi = "southern" if re.search(r"sud|south", r["hemisphere"], re.I) else "northern"
        ours.setdefault((r["variable"], hemi), {}).setdefault((r["line_no"], norm(r["line_en"]) or norm(r["line_fr"])), {})[r["period_no"]] = (num(r["value_printed"]), r["value_printed"], r["ref"])
    wb = openpyxl.load_workbook(workbook, read_only=True, data_only=True)
    same = diff = only_theirs = only_ours = 0
    shown = []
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
            keys = list(mine)
            names = [k[1] for k in keys]
            used = set()
            for name, r in lines:
                hit = next((k for k in keys if k[1] == name and k not in used), None)
                if hit is None:
                    close = difflib.get_close_matches(name, [n for k, n in zip(keys, names) if k not in used], 1, 0.75)
                    hit = next((k for k in keys if close and k[1] == close[0] and k not in used), None)
                if hit is None:
                    only_theirs += sum(1 for i in periods if r[i] is not None)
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
                    elif abs(t - o[0]) < 1e-6:
                        same += 1
                    else:
                        diff += 1
                        shown.append(f"  {var:10} {hemi[:5]} {name[:24]:24} {str(head[i]):>10}: theirs {r[i]!s:>9}  ours {o[1]:>9}   {o[2]}")
    print(f"{same} cells agree, {diff} differ, {only_theirs} only in the workbook, {only_ours} only in folio")
    print("\n".join(shown))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
