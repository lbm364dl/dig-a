from __future__ import annotations

import hashlib
import json
import os
import re
import statistics

from . import lib, numfmt, structure
from . import pin as P
from .cite import FN_EL
from .element import Element

ROMAN = r"(?=[IVX])X{0,3}(?:IX|IV|V?I{0,3})"
NUMERALS = re.compile(rf"^(?:{ROMAN}|\d{{1,4}})(?:\s*[-–/.]\s*(?:{ROMAN}|\d{{1,4}})|\s+(?:{ROMAN}|\d{{1,4}}))*\.?$")
TALL_LINES = 1.6
INK_LINES = 1.6
OFF_LINE = 0.6
OVERLAP_SHARE = 0.5
EMPTY_INK_SHARE = 0.2
NOTE_WORDS = 2
GAPS_NEEDED = 8


def _valid_box(box) -> bool:
    return (
        isinstance(box, (list, tuple))
        and len(box) == 4
        and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in box)
        and box[2] > box[0]
        and box[3] > box[1]
    )


def _valid_poly(poly) -> bool:
    if not (isinstance(poly, (list, tuple)) and len(poly) >= 3):
        return False
    xs, ys = [], []
    for pt in poly:
        if not (isinstance(pt, (list, tuple)) and len(pt) == 2
                and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in pt)):
            return False
        xs.append(pt[0])
        ys.append(pt[1])
    return max(xs) > min(xs) and max(ys) > min(ys)


def _cell_box(c: dict) -> list | None:
    b = c.get("box")
    if _valid_box(b):
        return list(b)
    p = c.get("poly")
    if _valid_poly(p):
        xs = [pt[0] for pt in p]
        ys = [pt[1] for pt in p]
        return [min(xs), min(ys), max(xs), max(ys)]
    return None


class Cells:
    def __init__(self, el: Element, st: dict | None = None, gray=None):
        self.el, self.st = el, st or el.state()
        self.fmt = numfmt.of(el.ref.slug)
        self.side = P.load(el, self.st)
        self.hand = P.agent_boxes(el, self.st)
        self.why_not = P.unplaced_reasons(el, self.st)
        self.cells: dict = {}
        if self.side and not self.side.get("stale"):
            for c in self.side.get("cells") or []:
                b = c.get("box")
                if not b or isinstance(b[0], list) or c.get("status") == "no_token" and c.get("how") not in ("agent", "reading"):
                    continue
                if c.get("how") in ("token", "crop", "ink", "agent", "reading", "grid") \
                        and not (c.get("how") == "grid" and c.get("status") in ("no_token", None)):
                    self.cells[(c["row"], c["col"])] = dict(c)
        for (r, k), h in self.hand.items():
            c = self.cells.get((r, k)) or {"row": r, "col": k, "status": None}
            self.cells[(r, k)] = {**c, "box": h["box"], "how": "agent", "parts": h.get("parts")}
        for (r, k) in list(self.cells):
            if self.empty_value(r, k):
                self.cells.pop((r, k))
        self.pitch = float((self.side or {}).get("pitch") or 10.0)
        self.kind = self.st.get("kind")
        self.text_like = P.text_like(el, self.st)
        self.notes = bool(FN_EL.match(el.ref.element))
        self._gray, self._scales, self._words, self._keys = gray, None, None, None
        self.lines = structure.figure_lines(self.st)       # a figure printed once for several lines: {(row, col): the lines}

    @classmethod
    def of(cls, rec: dict, gray=None):
        cx = cls.__new__(cls)
        cx.el, cx.side, cx.hand, cx.fmt = None, None, {}, None
        cx.st = {"rows": rec["rows"], "spans": rec.get("spans") or {}, "kind": rec.get("kind"), "holds": rec.get("holds") or {}}
        cx.lines = structure.figure_lines(cx.st)
        cx.cells = {tuple(key.split("/", 1)): dict(c) for key, c in rec["cells"].items()}
        cx.why_not = {tuple(key.split("/", 1)): w for key, w in (rec.get("why_not") or {}).items()}
        cx.pitch, cx.kind, cx.text_like = float(rec["pitch"]), rec.get("kind"), bool(rec.get("text_like"))
        cx.notes = bool(FN_EL.match(lib.Ref.parse(rec["ref"]).element or ""))
        cx._gray, cx._scales, cx._words = gray, None, list(rec.get("words") or [])
        cx._keys = {tuple(key.split("/", 1)) for key in rec.get("keys") or []}
        return cx

    def value(self, r, k) -> str:
        return str((self.st["rows"].get(r) or {}).get(k) or "")

    def empty_value(self, r, k) -> bool:
        return bool(P.EMPTY_CELL.match(self.value(r, k)))

    def is_fig(self, r, k) -> bool:
        return bool(P.isfig(self.value(r, k).strip(), self.fmt))

    def is_numeral(self, r, k) -> bool:
        v = self.value(r, k).strip()
        return self.is_fig(r, k) or bool(NUMERALS.match(v))

    def clean(self, r, k) -> bool:
        c = self.cells.get((r, k)) or {}
        how = c.get("how")
        if how == "reading":
            try:
                conf = float(c.get("conf") or 0)
            except (TypeError, ValueError):
                conf = 0.0
            engines = c.get("engines")
            has_diga_cell = isinstance(engines, (list, tuple, set)) and "diga-cell" in engines
            return (
                self.is_fig(r, k)
                and c.get("status") == "traced"
                and c.get("verified_by") != "vlm_only"
                and has_diga_cell
                and conf >= 0.90
                and (_valid_box(c.get("box")) or _valid_poly(c.get("poly")))
            )
        if how not in ("token", "crop"):
            return False
        v, t = self.value(r, k), str(c.get("token") or "")
        if self.is_fig(r, k):
            return c.get("status") in ("traced", "text") and bool(P.dg(t)) and P.dg(t) == P.dg(P.main_fig(v))
        return c.get("status") == "text" and P.fold(t) == P.fold(v) and bool(P.fold(v))

    def gray(self):
        if self._gray is None:
            self._gray = P._page_gray(self.el.ref.slug, self.el.ref.page, 300)
        return self._gray

    def px(self, b):
        g = self.gray()
        Hp, Wp = g.shape
        return (int(b[0] / 1000 * Wp), int(b[1] / 1000 * Hp), int(b[2] / 1000 * Wp) + 1, int(b[3] / 1000 * Hp) + 1)

    def scales(self):
        if self._scales is None:
            g = self.gray()
            Hp, Wp = g.shape
            tr = [c for (r, k), c in self.cells.items() if self.clean(r, k) and self.is_fig(r, k) and P.dg(c.get("token"))]
            if not tr:
                self._scales = (0.6 * self.pitch / 1000 * Hp, 0.4 * self.pitch / 1000 * Wp)
            else:
                self._scales = (statistics.median(c["box"][3] - c["box"][1] for c in tr) / 1000 * Hp,
                                statistics.median((c["box"][2] - c["box"][0]) / len(P.dg(c["token"])) for c in tr) / 1000 * Wp)
        return self._scales

    def keys(self):
        if self._keys is None:
            try:
                self._keys = set(self.el.keys(self.st))
            except Exception:
                self._keys = set()
        return self._keys

    def words(self):
        if self._words is None:
            self._words = P._page_words(self.el.ref.slug, self.el.ref.page) or []
        return self._words

    def parts(self, r, k):
        c = self.cells[(r, k)]
        return c.get("parts") or [c["box"]]

    def ink_lines(self, b):
        g = self.gray()
        if g is None:
            return None
        import cv2
        import numpy as np
        x0, y0, x1, y1 = self.px(b)
        roi = g[y0:y1, x0:x1]
        if roi.size == 0:
            return None
        n, _, stats, _ = cv2.connectedComponentsWithStats((roi < min(170, float(np.median(roi)) - 60)).astype(np.uint8), 8)
        cs = [tuple(int(v) for v in stats[i, :4]) for i in range(1, n) if stats[i, 3] >= 4 and stats[i, 2] < 3 * stats[i, 3]]
        if not cs:
            return None
        gh = statistics.median(c[3] for c in cs)
        cs = [c for c in cs if not (c[2] < 0.2 * c[3] and c[3] > 2 * gh)]
        if not cs:
            return None
        ext = max(c[1] + c[3] for c in cs) - min(c[1] for c in cs)
        return gh / g.shape[0] * 1000, ext / gh

    def line_gap(self) -> float:
        if getattr(self, "_gap", None) is None:
            bs = sorted((c["box"] for (r, k), c in self.cells.items()
                         if c.get("how") != "grid" and not c.get("parts") and self.is_numeral(r, k)), key=lambda b: b[1])
            gaps = []
            for i, a in enumerate(bs):
                ya, ha = (a[1] + a[3]) / 2, a[3] - a[1]
                for b in bs[i + 1:]:
                    dy = (b[1] + b[3]) / 2 - ya
                    if dy >= 0.5 * ha and min(a[2], b[2]) - max(a[0], b[0]) >= 0.5 * min(a[2] - a[0], b[2] - b[0]):
                        gaps.append(dy)
                        break
            self._gap = statistics.median(gaps) if len(gaps) >= GAPS_NEEDED else 0.0
        return self._gap

    def repeats(self, r, k) -> bool:
        v = P.fold(self.value(r, k))
        return sum(1 for vals in self.st["rows"].values() if P.fold(str(vals.get(k) or "")) == v) > 1

    def row_line(self, r, k):
        ys = []
        for (rr, kk), c in self.cells.items():
            if rr == r and kk != k and self.clean(rr, kk) and self.is_numeral(rr, kk) and not self.repeats(rr, kk):
                b = _cell_box(c)
                if b is not None:
                    ys.append((b[1] + b[3]) / 2)
        return statistics.median(ys) if len(ys) >= 2 else None


def estimated(cx: Cells, r: str, k: str) -> str | None:
    c = cx.cells[(r, k)]
    if c.get("how") == "grid" and (r, k) not in cx.why_not:
        return "its box is the grid's estimate of where the cell stands: nobody found it printed there"
    return None


def taller_than_line(cx: Cells, r: str, k: str) -> str | None:
    if not cx.is_numeral(r, k) or "\n" in cx.value(r, k) or len(cx.parts(r, k)) > 1:
        return None
    if any(k in (s.get("cols") or []) and s.get("down") for s in (cx.st.get("spans") or {}).get(r) or []) or (r, k) in cx.lines:
        return None
    b = _cell_box(cx.cells[(r, k)])
    if b is None:
        return None
    ink = cx.ink_lines(b)
    if ink is None:
        return None
    gh, lines = ink
    n = (b[3] - b[1]) / max(cx.pitch, 1.25 * gh, cx.line_gap())
    if n >= TALL_LINES and lines >= INK_LINES:
        return f"one line of print, boxed {n:.1f} lines high over ink {lines:.1f} glyphs high"
    return None


def off_line(cx: Cells, r: str, k: str) -> str | None:
    if cx.text_like or cx.clean(r, k) or not cx.is_numeral(r, k):
        return None
    return _off_line(cx, r, k)


def same_word_elsewhere(cx: Cells, r: str, k: str) -> str | None:
    if cx.text_like or not cx.clean(r, k) or not cx.repeats(r, k) or not cx.is_numeral(r, k):
        return None
    why = _off_line(cx, r, k)
    return f"boxed on a word its column prints more than once, {why}" if why else None


def _off_line(cx: Cells, r: str, k: str) -> str | None:
    lines = cx.lines.get((r, k)) or [r]          # a figure printed once for several lines stands anywhere beside them
    ys = [y for y in (cx.row_line(x, k) for x in lines) if y is not None]
    if not ys:
        return None
    b = _cell_box(cx.cells[(r, k)])
    if b is None:
        return None
    yc = (b[1] + b[3]) / 2
    dy = max(0.0, min(ys) - yc, yc - max(ys))
    order = list(cx.st["rows"])
    i = order.index(lines[-1] if yc > max(ys) else lines[0])
    j = i + 1 if yc > max(ys) else i - 1
    toward = cx.value(order[j], k) if 0 <= j < len(order) else ""
    if not toward.strip() or P.EMPTY_CELL.match(toward):
        return None
    if dy >= OFF_LINE * cx.pitch and not any(b[1] <= y <= b[3] for y in ys):
        return f"{dy / cx.pitch:.1f} lines off the line its row's other cells are printed on"
    return None


def overlap(cx: Cells, r: str, k: str) -> str | None:
    if not cx.is_numeral(r, k) or cx.clean(r, k):
        return None
    mine = cx.parts(r, k)
    for (rr, kk) in cx.cells:
        if (rr, kk) == (r, k) or not cx.is_numeral(rr, kk):
            continue
        theirs = cx.parts(rr, kk)
        if theirs == mine and P.fold(cx.value(rr, kk)) == P.fold(cx.value(r, k)):
            continue
        inter = sum(max(0.0, min(b[2], o[2]) - max(b[0], o[0])) * max(0.0, min(b[3], o[3]) - max(b[1], o[1])) for b in mine for o in theirs)
        if inter >= OVERLAP_SHARE * max(1e-6, sum((o[2] - o[0]) * (o[3] - o[1]) for o in theirs)):
            return f"its box covers half or more of {rr}/{kk}'s ('{cx.value(rr, kk)[:20]}')"
    return None


def empty(cx: Cells, r: str, k: str) -> str | None:
    if cx.clean(r, k) or cx.gray() is None:
        return None
    hd, _ = cx.scales()
    g = cx.gray()
    import numpy as np
    v = cx.value(r, k)
    n = (P.glyphs_of(v) if cx.is_fig(r, k) else P.text_chars(v)) - v.count("?")
    if n <= 0:
        return None
    ink, need = 0, n * 0.12 * hd * hd
    for b in cx.parts(r, k):
        x0, y0, x1, y1 = cx.px(b)
        roi = g[y0:y1, x0:x1]
        if roi.size:
            med = float(np.median(g[max(0, y0 - 20):y1 + 20, max(0, x0 - 20):x1 + 20]))
            ink += int((roi < min(170, med - 60)).sum())
    if ink < EMPTY_INK_SHARE * need:
        return f"its box holds {ink / need:.0%} of the ink its text needs"
    return None


def cut(cx: Cells, r: str, k: str) -> str | None:
    if not cx.is_fig(r, k) or cx.clean(r, k) or cx.gray() is None or len(cx.parts(r, k)) > 1:
        return None
    hd, wd = cx.scales()
    g = cx.gray()
    Hp, Wp = g.shape
    px = cx.px(cx.cells[(r, k)]["box"])
    run = P._ink_blobs(g, (px[0], max(0, px[1] - 2), px[2], min(Hp, px[3] + 2)), hd, wide=True)
    if not run:
        return None
    others = [(f"{rr}/{kk}", cx.px(o["box"]), cx.value(rr, kk)) for (rr, kk), o in cx.cells.items() if rr == r and kk != k]
    try:
        why = P.cut_by_box(g, run, px, hd, (r, k) in cx.keys(), others, wd)
    except Exception:
        return None
    return None if why and "right of the figure found" in why else why


WORD = re.compile(r"[^\W_]{2,}|\d+")


def _words_of(s) -> set:
    return set(WORD.findall(str(s or "").lower()))


def note_takes_other(cx: Cells, r: str, k: str) -> str | None:
    if not cx.notes or cx.is_fig(r, k) or "▦" in cx.value(r, k):
        return None
    own = _words_of(cx.value(r, k)) | set().union(*[_words_of(v) for v in (cx.st["rows"].get(r) or {}).values()])
    others = set()
    for rr, vals in cx.st["rows"].items():
        if rr != r:
            for v in vals.values():
                others |= _words_of(v)
    own = {P.fold(w) for w in own if len(P.fold(w)) >= 3}
    others = {P.fold(w) for w in others if len(P.fold(w)) >= 4 and not any(ch.isdigit() for ch in w)} - own
    took = []
    for b in cx.parts(r, k):
        for t in cx.words():
            x, y = (t["box"][0] + t["box"][2]) / 2, (t["box"][1] + t["box"][3]) / 2
            f = P.fold(t.get("text"))
            if b[0] <= x <= b[2] and b[1] <= y <= b[3] and f and not any(w in f for w in own) and any(w in f for w in others):
                took.append(str(t.get("text")))
    if len(took) >= NOTE_WORDS:
        return f"its box takes in words of another line: {', '.join(took[:4])}"
    return None


SUSPECT = re.compile(r"^(r\d+|header)/([^ ]+) \((.*)\)$", re.S)


def placement_faults(el: Element) -> dict:
    out = {}
    for s in P.placement(el)["suspect"]:
        m = SUSPECT.match(s)
        if m:
            out.setdefault((m.group(1), m.group(2)), m.group(3))
    return out


RULES = {"estimated": estimated, "taller_than_line": taller_than_line, "off_line": off_line, "same_word_elsewhere": same_word_elsewhere,
         "overlap": overlap, "empty": empty, "cut": cut, "note_takes_other": note_takes_other}
HAND_IN = ("estimated", "taller_than_line", "overlap", "empty", "cut", "note_takes_other", "placement")
NOT_A_BOX = ("estimated",)
CLEAN_TOO = ("same_word_elsewhere",)


def look(el: Element, rules=None, gray=None) -> dict:
    rules = tuple(rules or tuple(RULES) + ("placement",))
    st = el.state()
    if not st["rows"] or st.get("retired"):
        return {}
    cx = Cells(el, st, gray)
    out: dict = {}
    for (r, k) in sorted(cx.cells):
        clean = cx.clean(r, k)
        for name in rules:
            fn = RULES.get(name)
            if fn is None or clean and name not in CLEAN_TOO:
                continue
            why = fn(cx, r, k)
            if why:
                out.setdefault((r, k), []).append((name, why))
    if "placement" in rules:
        for key, why in placement_faults(el).items():
            if key in cx.cells:
                out.setdefault(key, []).append(("placement", why))
    return out


def box_fp(parts) -> str:
    return hashlib.sha1(json.dumps([[round(float(x), 1) for x in b] for b in parts]).encode()).hexdigest()[:12]


def current_parts(el: Element, st: dict | None = None) -> dict:
    cx = Cells(el, st)
    return {key: cx.parts(*key) for key in cx.cells}


def confirmations(el: Element) -> dict:
    out = {}
    for e in el.events():
        if e["event"] == "box_confirmed":
            out[(e["row"], e["col"])] = e
    return out


def confirmed_now(el: Element, st: dict | None = None) -> dict:
    parts = current_parts(el, st)
    return {key: e for key, e in confirmations(el).items() if key in parts and e.get("box") == box_fp(parts[key])}


def switch_spec(cfg: dict | None = None):
    spec = os.environ.get("DIGA_BOX_RULES")
    if spec is None:
        if cfg is None:
            from . import runner
            cfg = runner.config()
        spec = (cfg.get("boxes") or {}).get("rules", False)
    return spec


def arm(spec, slug: str | None, unit: str | None) -> bool:
    s = str(spec).strip().lower()
    if s in ("", "0", "false", "off", "no"):
        return False
    if s in ("1", "true", "on", "yes"):
        return True
    if s == "half":
        return int(hashlib.sha1(f"{slug}/{unit}".encode()).hexdigest(), 16) % 2 == 1
    raise ValueError(f"box rules: {spec!r} is not on, off or half")


def on_for(slug: str, unit: str | None) -> bool:
    from . import runner
    run, _ = runner.active_run()
    if run is not None:
        return bool(run.get("box_rules"))
    try:
        return arm(switch_spec(), slug, unit)
    except ValueError:
        return False


PER_SHEET = 12
TILE_W = 640
LINE_PX = 34


def sheets_path(slug: str):
    return lib.cache_dir(slug) / "boxsheets.jsonl"


def _font(size: int):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _tile(cx: Cells, r: str, k: str, why: list, n: int):
    from PIL import Image, ImageDraw
    g = cx.gray()
    Hp, Wp = g.shape
    L = cx.pitch / 1000 * Hp
    ps = [cx.px(b) for b in cx.parts(r, k)]
    x0, y0, x1, y1 = min(p[0] for p in ps), min(p[1] for p in ps), max(p[2] for p in ps), max(p[3] for p in ps)
    mx, my = max(3 * L, 0.4 * (x1 - x0)), 2.2 * L
    X0, Y0, X1, Y1 = max(0, int(x0 - mx)), max(0, int(y0 - my)), min(Wp, int(x1 + mx)), min(Hp, int(y1 + my))
    s = max(1.0, min(4.0, LINE_PX / max(1.0, L)))
    if (X1 - X0) * s > 2 * TILE_W:
        s = max(0.5, 2 * TILE_W / (X1 - X0))
    im = Image.fromarray(g[Y0:Y1, X0:X1]).convert("RGB").resize((max(1, int((X1 - X0) * s)), max(1, int((Y1 - Y0) * s))), Image.LANCZOS)
    d = ImageDraw.Draw(im)
    for (rr, kk) in cx.cells:
        if (rr, kk) == (r, k):
            continue
        for b in cx.parts(rr, kk):
            p = cx.px(b)
            if p[2] < X0 or p[0] > X1 or p[3] < Y0 or p[1] > Y1:
                continue
            d.rectangle([(p[0] - X0) * s, (p[1] - Y0) * s, (p[2] - X0) * s, (p[3] - Y0) * s], outline=(90, 150, 230), width=1)
    for p in ps:
        d.rectangle([(p[0] - X0) * s - 1, (p[1] - Y0) * s - 1, (p[2] - X0) * s + 1, (p[3] - Y0) * s + 1], outline=(220, 0, 0), width=2)
    head = Image.new("RGB", (max(im.width, 360), 44), "white")
    hd = ImageDraw.Draw(head)
    hd.text((4, 2), f"{n}. {r}/{k} '{cx.value(r, k)[:40]}'", fill=(0, 0, 150), font=_font(16))
    hd.text((4, 23), "; ".join(name.replace("_", " ") for name, _ in why)[:90], fill=(120, 0, 0), font=_font(14))
    out = Image.new("RGB", (head.width, head.height + im.height), "white")
    out.paste(head, (0, 0))
    out.paste(im, (0, head.height))
    return out


def make_sheets(el: Element, flagged: dict, out_dir=None) -> list[dict]:
    from PIL import Image
    cx = Cells(el)
    if cx.gray() is None:
        raise lib.DigaError(f"{el.ref}: the scan cannot be drawn here (no PDF renderer)")
    keys = [key for key in sorted(flagged) if key in cx.cells]
    d = out_dir or lib.cache_dir(el.ref.slug) / "boxsheets"
    d.mkdir(parents=True, exist_ok=True)
    stamp = re.sub(r"\D", "", lib.now())[:14]
    made = []
    for s in range(0, len(keys), PER_SHEET):
        part = keys[s:s + PER_SHEET]
        tiles = [_tile(cx, r, k, flagged[(r, k)], s + i + 1) for i, (r, k) in enumerate(part)]
        W = max(2 * TILE_W + 30, max(t.width for t in tiles) + 20)
        rows, row, w = [], [], 10
        for t in tiles:
            if row and w + t.width + 10 > W:
                rows.append(row)
                row, w = [], 10
            row.append(t)
            w += t.width + 10
        if row:
            rows.append(row)
        sheet = Image.new("RGB", (W, sum(max(t.height for t in rw) + 12 for rw in rows) + 10), (235, 235, 235))
        y = 10
        for rw in rows:
            x = 10
            for t in rw:
                sheet.paste(t, (x, y))
                x += t.width + 10
            y += max(t.height for t in rw) + 12
        path = d / f"{el.ref.page:04d}-{el.ref.element}-{stamp}-{s // PER_SHEET + 1}.png"
        sheet.save(path)
        rec = {"ref": str(el.ref), "sheet": str(path), "at": lib.now(),
               "cells": {f"{r}/{k}": {"n": s + i + 1, "box": box_fp(cx.parts(r, k)), "rules": [x for x, _ in flagged[(r, k)]]}
                         for i, (r, k) in enumerate(part)}}
        lib.append_jsonl(sheets_path(el.ref.slug), lambda ex, rec=rec: rec)
        made.append(rec)
    return made


def sheet_of(el: Element, r: str, k: str, fp: str) -> dict | None:
    p = sheets_path(el.ref.slug)
    if not p.exists():
        return None
    best = None
    for rec in lib.read_jsonl(p):
        c = (rec.get("cells") or {}).get(f"{r}/{k}")
        if rec.get("ref") == str(el.ref) and c and c.get("box") == fp:
            best = {**rec, "n": c.get("n")}
    return best


def confirm(el: Element, r: str, k: str, seen: str, by: str) -> dict:
    if not (seen or "").strip():
        raise lib.DigaError(f"say what the crop shows at {el.ref}/{r}/{k}: --right \"what you see in its box\"")
    cx = Cells(el)
    if (r, k) not in cx.cells:
        raise lib.DigaError(f"{el.ref}/{r}/{k} has no box to confirm: box it (dig-a pin {el.ref}/{r}/{k} --box X0 Y0 X1 Y1 --fit) "
                             "or say why it cannot be placed")
    if cx.cells[(r, k)].get("how") == "grid":
        raise lib.DigaError(f"{el.ref}/{r}/{k}: its box is the grid's estimate, not a box: place it where it is printed "
                             f"(dig-a pin {el.ref}/{r}/{k} --box X0 Y0 X1 Y1 --fit, or --auto --fit) or say why it cannot be placed")
    fp = box_fp(cx.parts(r, k))
    sh = sheet_of(el, r, k, fp)
    if sh is None:
        raise lib.DigaError(f"{el.ref}/{r}/{k}: no close crop of its box as it is now: dig-a pin {el.ref} --sheet "
                             f"(open the picture), then dig-a pin {el.ref}/{r}/{k} --right \"what you see\"")
    from . import guide as G
    if G.in_run() and any(e.get("sheet") == sh["sheet"] and e.get("sh") == G._shell() for e in G.entries("box_sheet")):
        raise lib.DigaError(f"{el.ref}/{r}/{k}: the crop sheet was made in this same command, so nobody has looked at it yet: "
                             f"open {sh['sheet']}, then, as its own command, dig-a pin {el.ref}/{r}/{k} --right \"what you see\"")
    rules = [x for x, _ in look(el).get((r, k)) or []]
    return el._append("box_confirmed", by, row=r, col=k, box=fp, seen=seen.strip()[:300], sheet=sh["sheet"], n=sh.get("n"),
                      rules=rules, version=el.state()["version"])


ADVICE = ("off_line", "same_word_elsewhere")


def asked(el: Element) -> dict:
    st = el.state()
    if not st["rows"] or st.get("retired"):
        return {"not_a_box": {}, "flagged": {}, "advice": {}}
    seen = look(el, HAND_IN + ADVICE)
    ok = confirmed_now(el, st)
    fl = {key: [x for x in w if x[0] in HAND_IN] for key, w in seen.items() if any(x[0] in HAND_IN for x in w)}
    not_box = {key: w for key, w in fl.items() if any(n in NOT_A_BOX for n, _ in w)}
    return {"not_a_box": not_box,
            "flagged": {key: w for key, w in fl.items() if key not in not_box and key not in ok},
            "advice": {key: [x for x in w if x[0] in ADVICE] for key, w in seen.items() if key not in fl and key not in ok}}
