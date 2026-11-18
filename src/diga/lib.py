"""The library on disk: where things live, and the small file primitives.

library/
  blobs/<sha256>.pdf          source files by content hash (not in git)
  cache/<slug>/               rendered pages, text-layer survey (derived, not in git)
  sources/<slug>/
    source.json               identity, where it came from, facts with their basis
    map.jsonl                 what the book holds and where (append-only)
    anchors.jsonl             pdf page <-> printed page label, each one observed
    notes.md                  what readers have learned about this book
    pages/0279/<element>/
      events.jsonl            everything that happened to this element, in order
      readings/<id>.json      one reading by one method; never edited
      evidence/<hash>.png     crops cited by corrections
"""
from __future__ import annotations

import datetime
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path


class FolioError(Exception):
    pass


def home() -> Path:
    env = os.environ.get("FOLIO_HOME")
    if env:
        return Path(env)
    for d in [Path.cwd(), *Path.cwd().parents]:
        if (d / "library" / "sources").is_dir():
            return d / "library"
    return Path(__file__).resolve().parents[2] / "library"


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def who(by: str | None) -> str:
    by = by or os.environ.get("FOLIO_BY")
    if not by:
        raise FolioError("say who is writing: --by NAME (or set FOLIO_BY)")
    return by


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def append_jsonl(path: Path, make) -> dict:
    """Append one record under a lock. `make(existing)` builds it, so sequence
    numbers and stale-value checks see what other writers already appended."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        existing = [json.loads(l) for l in f.read().splitlines() if l.strip()]
        rec = make(existing)
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        f.flush()
    return rec


def slugify(s: str, fallback: str = "x", limit: int = 24) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(s).strip()).strip("_").lower()
    return s[:limit].strip("_") or fallback


# ---- sources -------------------------------------------------------------

def source_dir(slug: str) -> Path:
    root = home() / "sources"
    if (root / slug).is_dir():
        return root / slug
    hits = [d for d in root.glob("*") if d.is_dir() and d.name.startswith(slug)] if root.is_dir() else []
    if len(hits) == 1:
        return hits[0]
    raise FolioError(f"no source '{slug}'" if not hits else f"'{slug}' is ambiguous: {[h.name for h in hits]}")


def source(slug: str) -> dict:
    return read_json(source_dir(slug) / "source.json")


def blob(slug: str) -> Path:
    src = source(slug)
    p = home() / "blobs" / f"{src['sha256']}.pdf"
    if not p.exists():
        raise FolioError(
            f"the file for '{src['slug']}' is not in {p.parent} (sha256 {src['sha256']}); "
            f"it came from: {src.get('obtained_from')}")
    return p


def cache_dir(slug: str) -> Path:
    d = home() / "cache" / source(slug)["slug"]
    d.mkdir(parents=True, exist_ok=True)
    return d


def read_map(slug: str, everything: bool = False) -> list[dict]:
    """The map as it stands: a later line with the same id replaces the earlier one. An item dropped as the duplicate of another
    (`map-set mNNN --same-as mMMM`, or `--drop "why"`: a version with `dropped`) is left out, and an item that sat in it is shown in
    the item it duplicated (`parent` is that item; `parent_dropped` the one recorded). `everything`: every item's last line as
    stored, the dropped ones too (to write a new version, or to see what the map ever held)."""
    out: dict[str, dict] = {}
    for m in read_jsonl(source_dir(slug) / "map.jsonl"):
        out[m["id"]] = m
    if everything:
        return list(out.values())
    gone = {i: m.get("same_as") for i, m in out.items() if m.get("dropped")}
    if not gone:
        return list(out.values())
    res = []
    for m in out.values():
        if m["id"] in gone:
            continue
        if m.get("parent") in gone:
            m = {**m, "parent_dropped": m["parent"]}
            m.pop("parent")
            to = live_item(m["parent_dropped"], gone)
            if to:
                m["parent"] = to
        res.append(m)
    return res


def live_item(item: str | None, gone: dict) -> str | None:
    """The item a dropped one stands for now: its `same_as`, followed while that was dropped too (None: dropped with no other)."""
    seen = set()
    while item in gone and item not in seen:
        seen.add(item)
        item = gone[item]
    return None if item in gone else item


_DROPPED: dict = {}


def map_dropped(slug: str) -> dict[str, str | None]:
    """{dropped item: the item it was the same as, or None}, read once while map.jsonl is unchanged (asked for every element)."""
    p = source_dir(slug) / "map.jsonl"
    try:
        sig = (p.stat().st_mtime_ns, p.stat().st_size)
    except OSError:
        return {}
    if _DROPPED.get(str(p), (None,))[0] != sig:
        last: dict = {}
        for m in read_jsonl(p):
            last[m["id"]] = m
        _DROPPED[str(p)] = (sig, {i: m.get("same_as") for i, m in last.items() if m.get("dropped")})
    return _DROPPED[str(p)][1]


def page_facts(slug: str) -> dict[int, dict]:
    """What a quick look at each page found (kind, printed number, heading); the latest look wins."""
    return {r["pdf_page"]: r for r in read_jsonl(source_dir(slug) / "skims.jsonl")}


ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


def page_number(label) -> tuple[str, int] | None:
    """A printed page label as (series, number): arabic and roman run separately."""
    t = re.sub(r"[^0-9a-z]", "", str(label or "").lower())
    if t.isdigit():
        return ("arabic", int(t))
    if t and all(c in ROMAN for c in t):
        vals = [ROMAN[c] for c in t]
        return ("roman", sum(-v if i + 1 < len(vals) and v < vals[i + 1] else v for i, v in enumerate(vals)))
    return None


# ---- references ----------------------------------------------------------
# slug/p279                    a page
# slug/p279/t193               an element on it (a table, the page text, ...)
# slug/p279/t193/r012          a row            slug/p279/t193/r012/mais   a cell
# slug/p279/t193@4/r012/mais   the same cell as it stood at version 4

class Ref:
    def __init__(self, slug, page=None, element=None, version=None, row=None, col=None):
        self.slug, self.page, self.element = slug, page, element
        self.version, self.row, self.col = version, row, col

    @classmethod
    def parse(cls, s: str) -> "Ref":
        parts = s.strip().strip("/").split("/")
        r = cls(parts[0])
        if len(parts) > 1:
            m = re.fullmatch(r"p0*(\d+)", parts[1])
            if not m:
                raise FolioError(f"bad reference '{s}': expected slug/p<pdf page>/...")
            r.page = int(m.group(1))
        if len(parts) > 2:
            el, _, v = parts[2].partition("@")
            r.element, r.version = el, int(v) if v else None
        if len(parts) > 3:
            r.row = parts[3]
        if len(parts) > 4:
            r.col = parts[4]
        if len(parts) > 5:
            raise FolioError(f"bad reference '{s}': too many parts")
        r.slug = source(r.slug)["slug"]
        return r

    def __str__(self) -> str:
        s = self.slug
        if self.page is not None:
            s += f"/p{self.page}"
        if self.element:
            s += f"/{self.element}" + (f"@{self.version}" if self.version is not None else "")
        if self.row:
            s += f"/{self.row}"
        if self.col:
            s += f"/{self.col}"
        return s

    def need(self, *levels: str) -> "Ref":
        for lv in levels:
            if getattr(self, lv) is None:
                raise FolioError(f"'{self}' names no {lv}; expected slug/p<page>/<element>/<row>/<column>")
        return self


class slots:
    """At most `n` holders of `name` at a time, across every process on this machine (a pool for a shared service: a model gateway,
    a GPU). Each slot is a lock file; a caller takes a free one, or waits for the first to be given back. `with slots("vlm-csic", 6): …`"""

    def __init__(self, name: str, n: int, poll: float = 0.25):
        import re as _re
        self.dir = Path(os.environ.get("DIGA_SLOTS") or Path.home() / ".cache" / "dig-a" / "slots") / _re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
        self.n, self.poll, self.fh = max(1, int(n)), poll, None

    def __enter__(self):
        import fcntl
        import time as _time
        self.dir.mkdir(parents=True, exist_ok=True)
        while True:
            for i in range(self.n):
                fh = open(self.dir / f"{i}.lock", "w")
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.fh = fh
                    return self
                except OSError:
                    fh.close()
            _time.sleep(self.poll)

    def __exit__(self, *exc):
        import fcntl
        if self.fh:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()
            self.fh = None
        return False
