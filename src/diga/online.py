"""Never copies library/geo/ (R55: boundary data under a non-commercial licence; answers carry feature ids and areas, no geometry).

The viewer online (R31, docs/online.md): a static copy of what the viewer reads, page images for a Nextcloud folder,
one small function for logins and writes, and the way reviewers' writes come back into the books.

`dig-a publish OUT` writes
  OUT/site/   the static site and its function, ready for Cloudflare Pages or Vercel:
              public/ (index.html = the viewer page (viewer_page/, joined) with static.js, site.json, data/), lib/handler.js, functions/ (Cloudflare),
              api/ + vercel.json (Vercel), dev.mjs (a local run of the same handler)
  OUT/cloud/  the tree for the Nextcloud folder: images/<slug>/pNNNN.jpg (+ pNNNN-hi.jpg, pNNNN-max.jpg), <slug>/comments.json, books.json.
              The function writes <slug>/reviews/<time>-<user>-<id>.json there, one file per reviewer write.
It is incremental: an element, a page or an image is written again only when what it is made from changed
(OUT/.folio-publish.json keeps the signatures).

`dig-a reviews pull` reads those review files (a local copy of the folder, or over WebDAV) and turns them into the
book's own records: comments.jsonl events, a proposed fix into an open doubt on the cell (found_by "reviewer NAME"), and a figure
settled online (R48: kind settle) settled as the local viewer settles it (viewer.settle_cell, by "reviewer NAME") when the book still
holds what the reviewer saw, else kept as a comment on the cell; a settle the reviewer took back (kind unsettle) before the pull is
never applied.
What it imported is kept in library/sources/<slug>/reviews-imported.jsonl, so a second pull does nothing.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pymupdf

from . import lib, pdf, pin, viewer
from .element import Element

SCHEMA = 5                          # bump when the exported JSON changes shape: everything is written again
WEB = Path(__file__).with_name("web")
BASE_W, HI_CAP = 1400, 3000         # the page as first shown, and the cap of the sharp level (see docs/online.md)
MAX_CAP = 6000                      # the deep-zoom level: the scan's own width, when it is well past HI_CAP
Q_BASE, Q_HI, Q_MAX = 75, 72, 75
THUMB_W, Q_THUMB = 240, 70          # the page as a thumbnail, for skimming the book
_USER = re.compile(r"[a-z0-9][a-z0-9._-]{0,31}")
_FILE = re.compile(r"\d{8}T\d{9}Z-[a-z0-9][a-z0-9._-]{0,31}-[a-z0-9]{4,24}\.json")


def _dump(path: Path, obj) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    b = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(b)
    tmp.replace(path)
    return len(b)


def _stat(p: Path) -> str:
    try:
        s = p.stat()
        return f"{s.st_mtime_ns}:{s.st_size}"
    except OSError:
        return "-"


def _h(*parts) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:16]


def page_files(slug: str, page: int) -> list[Path]:
    """The rough-layer files of a page (OCR words, layout): a page's view and its rows' places depend on them."""
    c = lib.cache_dir(slug)
    return [c / d / f"p{page:04d}.json" for d in ("ocr", "words", "layout")]


def element_sig(el: Element) -> str:
    d = el.log.parent
    return _h(SCHEMA, _stat(el.log), _stat(pin.sidecar_path(el)), _stat(d / "readings"),
              *(_stat(f) for f in page_files(el.ref.slug, el.ref.page)), _stat(lib.source_dir(el.ref.slug) / "source.json"))


def book_meta_sig(slug: str) -> str:
    d = lib.source_dir(slug)
    return _h(_stat(d / "source.json"), _stat(d / "anchors.jsonl"), _stat(d / "map.jsonl"), *sorted(_stat(f) for f in (d / "method").glob("*.toml")))


# ---- the page images --------------------------------------------------------------------------------

def levels(pg) -> tuple[int, int | None, int | None]:
    """The widths a page is published at: (first view, sharp level or None, deep-zoom level or None). The sharp level is
    the scan's own width (more pixels than the scan has add nothing), capped; a page whose scan is no wider than the first
    view has none. The deep-zoom level is the scan's full width, only when it is well past the sharp level's cap. A page
    with no image (vector text) gets a sharp level at the cap."""
    native = None
    try:
        for info in pg.get_image_info():
            w_pt = info["bbox"][2] - info["bbox"][0]
            if w_pt > 0.5 * pg.rect.width and info.get("width"):
                n = info["width"] * pg.rect.width / w_pt
                native = max(native or 0, n)
    except Exception:
        native = None
    if native is None:
        return BASE_W, HI_CAP, None
    base = int(min(BASE_W, max(900, native)))
    hi = int(min(native, HI_CAP))
    mx = int(min(native, MAX_CAP))
    return base, (hi if hi > base * 1.2 else None), (mx if mx > HI_CAP * 1.15 else None)


def render(pg, width: int, quality: int) -> bytes:
    dpi = max(30, int(round(72.0 * width / pg.rect.width)))
    return pg.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB).tobytes("jpeg", jpg_quality=quality)


# ---- the site ------------------------------------------------------------------------------------------

def _inject(html: str) -> str:
    """viewer.html, unchanged but for two lines: static.js before the viewer's own script (versioned by its content, so
    a browser never keeps an old one), and its install() after it."""
    if "</head>" not in html or "</body>" not in html:
        raise lib.FolioError("the viewer page has no </head> or </body>: cannot add the online script")
    v = hashlib.sha1((WEB / "static.js").read_bytes()).hexdigest()[:10]
    html = html.replace("</head>", f'<script src="static.js?v={v}"></script>\n</head>', 1)
    i = html.rindex("</body>")
    return html[:i] + "<script>FOLIO_STATIC.install()</script>\n" + html[i:]


def _copy_code(site: Path) -> None:
    """The site's code: the page, static.js, the handler and both adapters (copied every time: it is small)."""
    pub = site / "public"
    pub.mkdir(parents=True, exist_ok=True)
    (pub / "index.html").write_text(_inject(viewer.page_html()))
    shutil.copy(WEB / "static.js", pub / "static.js")
    (pub / "favicon.ico").write_bytes(viewer.route("/favicon.ico", {})[1])
    for src, dst in (("lib/handler.js", "lib/handler.js"), ("dev.mjs", "dev.mjs"), ("package.json", "package.json"),
                     ("cloudflare/functions/fn/[[path]].js", "functions/fn/[[path]].js"), ("cloudflare/functions/_middleware.js", "functions/_middleware.js"),
                     ("cloudflare/wrangler.toml", "wrangler.toml"), ("vercel/api/fn.js", "api/fn.js"), ("vercel/middleware.js", "middleware.js"),
                     ("vercel/vercel.json", "vercel.json")):
        (site / dst).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(WEB / src, site / dst)
    gi = site / ".gitignore"
    if not gi.exists():
        gi.write_text(".dev.vars\n.vercel/\n.wrangler/\nnode_modules/\n")


def write_wrangler(path: Path, project: str | None, bucket: str | None) -> None:
    """The Cloudflare Pages config: the project's name, and the R2 bucket the function keeps its store in (bound as FOLIO_BUCKET).
    Names only: no secret goes in this file."""
    for name, what in ((project, "project"), (bucket, "bucket")):
        if name is not None and not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", name):
            raise lib.FolioError(f"{what} name '{name}': lower-case letters, digits and hyphens")
    t = path.read_text()
    if project:
        t = re.sub(r'^name = ".*"$', f'name = "{project}"', t, count=1, flags=re.M)
    if bucket:
        t += f'\n# the store (docs/online.md): reviewer writes, comments, books.json and the page images\n[[r2_buckets]]\nbinding = "FOLIO_BUCKET"\nbucket_name = "{bucket}"\n'
    path.write_text(t)


def parse_books(specs: list[str] | None) -> dict[str, set[int] | None]:
    """--books a b:302-305,310 -> {a: None (every read page), b: {302..305, 310}}; none named: every book with something read."""
    out: dict[str, set[int] | None] = {}
    if not specs:
        for f in sorted((lib.home() / "sources").glob("*/source.json")):
            s = lib.read_json(f)
            if viewer._logs(s["slug"]):
                out[s["slug"]] = None
        return out
    for spec in specs:
        for part in spec.split():
            slug, _, pages = part.partition(":")
            slug = lib.source(slug)["slug"]
            if not pages:
                out[slug] = None
                continue
            want: set[int] = set()
            for a, b in re.findall(r"(\d+)(?:-(\d+))?", pages):
                want.update(range(int(a), int(b or a) + 1))
            out[slug] = want
    return out


class Publisher:
    def __init__(self, out: Path, force: bool = False, images: str = "share", image_url: str | None = None,
                 function: str = "/fn", all_pages: bool = False, no_images: bool = False, say=print,
                 project: str | None = None, r2_bucket: str | None = None):
        geo = (lib.home() / "geo").resolve()
        if Path(out).resolve() == geo or geo in Path(out).resolve().parents:
            raise lib.FolioError("not publishing into library/geo/: its data is under a non-commercial licence (library/geo/README.md)")
        self.out, self.site, self.cloud = out, out / "site", out / "cloud"
        self.data = self.site / "public" / "data"
        self.force, self.images, self.image_url, self.function = force, images, image_url, function
        self.all_pages, self.no_images, self.say = all_pages, no_images, say
        self.project, self.r2_bucket = project, r2_bucket
        self.mf_path = out / ".folio-publish.json"
        mf = lib.read_json(self.mf_path, {}) or {}
        if mf.get("schema") != SCHEMA or force:
            mf = {"schema": SCHEMA, "elements": {}, "pages": {}, "images": {}}
        self.mf = mf
        self.n = {"elements": 0, "elements_kept": 0, "pages": 0, "pages_kept": 0, "images": 0, "images_kept": 0, "removed": 0,
                  "bytes_json": 0, "bytes_img": 0}

    # one element: its view, its cells and rows, and the other readings' comparisons
    def element(self, slug: str, log: Path) -> None:
        el = viewer._element(slug, log)
        ref = str(el.ref)
        sig = element_sig(el)
        base = self.data / slug / f"p{el.ref.page:04d}" / el.ref.element
        files = [base.with_suffix(".json"), base.with_suffix(".readings.json")]
        old = self.mf["elements"].get(ref)
        if old and old["sig"] == sig and files[0].exists():
            self.n["elements_kept"] += 1
            return
        try:
            v = viewer.element_view(ref)
        except Exception as e:            # an element that cannot be shown (no reading yet): left out, said
            self.say(f"  {ref}: left out ({type(e).__name__}: {e})")
            self.mf["elements"].pop(ref, None)
            return
        v["_cells"] = viewer.cells_view(ref)
        v["_rows"] = viewer.rows_placed(ref)
        try:                              # History online: the steps, as the local viewer shows them (the table at each step is not kept)
            from . import timeline
            v["_timeline"] = timeline.steps(ref)
        except Exception:
            pass
        others = {}
        for r in v["readings"]:
            if r["id"] == v.get("first_id") and v.get("first"):
                continue
            try:
                others[r["id"]] = viewer.element_view(ref, r["id"])["first"]
            except Exception:
                continue
        v["_readings"] = bool(others)
        self.n["bytes_json"] += _dump(files[0], v)
        if others:
            self.n["bytes_json"] += _dump(files[1], others)
        elif files[1].exists():
            files[1].unlink()
        self.mf["elements"][ref] = {"sig": sig}
        self.n["elements"] += 1

    def page(self, slug: str, page: int, doc, el_sigs: list[str]) -> None:
        key = f"{slug}/{page}"
        pg = pdf._page(doc, page)
        base, hi, mx = levels(pg)
        sig = _h(SCHEMA, book_meta_sig(slug), *el_sigs, *(_stat(f) for f in page_files(slug, page)), *([mx] if mx else []), "thumb")
        f = self.data / slug / f"p{page:04d}.json"
        old = self.mf["pages"].get(key)
        if not (old and old["sig"] == sig and f.exists()):
            pv = viewer.page_view(slug, page)
            try:
                pv["_coverage"] = viewer.coverage(slug, page)
            except Exception as e:
                pv["_coverage"] = {"slug": slug, "page": page, "available": False, "why": f"coverage failed when published: {e}", "left_out": []}
            try:            # the page's "Needs attention" list, read only (comments come from the online store; box faults need the scan)
                pv["_attention"] = {k: v for k, v in viewer.attention(slug, page, with_comments=False, cov=pv["_coverage"]).items() if k != "coverage"}
            except Exception:          # noqa: BLE001  (published without it: the viewer then shows no list)
                pass
            try:            # R84 online: the page's own well-printed digits, to compare a hard one with (cut from the page image in the browser)
                from . import pin as _pin
                pv["_digits"] = _pin.digit_samples(slug, page)
            except Exception:          # noqa: BLE001  (published without them: the card then offers none)
                pv["_digits"] = {}
            pv["_img"] = None if self.no_images else {"base": base, "hi": hi, "thumb": THUMB_W, **({"max": mx} if mx else {})}
            self.n["bytes_json"] += _dump(f, pv)
            self.mf["pages"][key] = {"sig": sig}
            self.n["pages"] += 1
        else:
            self.n["pages_kept"] += 1
        if self.no_images:
            return
        isig = _h(lib.source(slug)["sha256"], base, hi, Q_BASE, Q_HI)
        d = self.cloud / "images" / slug
        names = [(f"p{page:04d}.jpg", base, Q_BASE)] + ([(f"p{page:04d}-hi.jpg", hi, Q_HI)] if hi else [])
        self._max(slug, page, pg, mx)
        self._max(slug, page, pg, THUMB_W, "t", Q_THUMB)
        if self.mf["images"].get(key) == isig and all((d / n).exists() for n, _, _ in names):
            self.n["images_kept"] += 1
            return
        d.mkdir(parents=True, exist_ok=True)
        for n, w, q in names:
            b = render(pg, w, q)
            (d / n).write_bytes(b)
            self.n["bytes_img"] += len(b)
        stale = d / f"p{page:04d}-hi.jpg"
        if not hi and stale.exists():
            stale.unlink()
        self.mf["images"][key] = isig
        self.n["images"] += 1

    def _max(self, slug: str, page: int, pg, mx: int | None, suffix: str = "max", q: int = Q_MAX) -> None:
        """An extra level kept apart from the first two (the deep-zoom one, pNNNN-max.jpg; the thumbnail, pNNNN-t.jpg), so
        adding it does not render the other levels again."""
        key, f = f"{slug}/{page}", self.cloud / "images" / slug / f"p{page:04d}-{suffix}.jpg"
        done = self.mf.setdefault(f"images_{suffix}", {})
        if not mx:
            if f.exists():
                f.unlink()
            done.pop(key, None)
            return
        isig = _h(lib.source(slug)["sha256"], mx, q)
        if done.get(key) == isig and f.exists():
            return
        f.parent.mkdir(parents=True, exist_ok=True)
        b = render(pg, mx, q)
        f.write_bytes(b)
        self.n["bytes_img"] += len(b)
        done[key] = isig

    def book(self, slug: str, pages: set[int] | None) -> dict:
        logs = viewer._logs(slug)
        by_page: dict[int, list[Path]] = {}
        for log in logs:
            by_page.setdefault(int(log.parent.parent.name), []).append(log)
        read = sorted(by_page)
        want = [p for p in (range(1, lib.source(slug)["pdf_pages"] + 1) if self.all_pages else read) if pages is None or p in pages]
        b = viewer.book(slug)
        with pymupdf.open(lib.blob(slug)) as doc:
            for row in b["pages"]:
                r = pdf._page(doc, row["pdf"]).rect
                row["w"], row["h"] = round(r.width, 2), round(r.height, 2)
            b["published"] = sorted(want)
            self.n["bytes_json"] += _dump(self.data / slug / "book.json", b)
            keep_el, keep_pg = set(), set()
            for i, p in enumerate(want):
                sigs = []
                for log in by_page.get(p, []):
                    self.element(slug, log)
                    ref = str(viewer._element(slug, log).ref)
                    keep_el.add(ref)
                    sigs.append((self.mf["elements"].get(ref) or {}).get("sig", "-"))
                self.page(slug, p, doc, sigs)
                keep_pg.add(f"{slug}/{p}")
                if (i + 1) % 25 == 0:
                    self.say(f"  {slug}: {i + 1}/{len(want)} pages")
                    self.save()
        # what was published before and is gone now (a renamed element, a page no longer asked for)
        for ref in [r for r in self.mf["elements"] if r.startswith(slug + "/") and r not in keep_el]:
            _, p, e = ref.split("/")
            for suf in (".json", ".readings.json"):
                f = self.data / slug / f"p{int(p[1:]):04d}" / (e + suf)
                if f.exists():
                    f.unlink()
            del self.mf["elements"][ref]
            self.n["removed"] += 1
        for key in [k for k in self.mf["pages"] if k.startswith(slug + "/") and k not in keep_pg]:
            p = int(key.split("/")[1])
            for f in (self.data / slug / f"p{p:04d}.json", self.cloud / "images" / slug / f"p{p:04d}.jpg", self.cloud / "images" / slug / f"p{p:04d}-hi.jpg",
                      self.cloud / "images" / slug / f"p{p:04d}-max.jpg", self.cloud / "images" / slug / f"p{p:04d}-t.jpg"):
                if f.exists():
                    f.unlink()
            self.mf["pages"].pop(key, None)
            self.mf["images"].pop(key, None)
            self.mf.get("images_max", {}).pop(key, None)
            self.mf.get("images_t", {}).pop(key, None)
            self.n["removed"] += 1
        self.comments(slug)
        return {"slug": slug, "title": b["title"], "pages": len(want)}

    def comments(self, slug: str) -> None:
        """<slug>/comments.json in the Nextcloud tree: the book's comments as they stand, and which reviewer files are in them
        already (so the function and the page skip those)."""
        led = ledger(slug)
        aliases = {r["wid"]: r["became"]["comment"] for r in led if r.get("wid") and (r.get("became") or {}).get("comment")}
        _dump(self.cloud / slug / "comments.json", {"slug": slug, "published": lib.now(), "comments": viewer.comments(slug),
                                                    "imported": sorted(r["file"] for r in led), "aliases": aliases})

    def save(self) -> None:
        self.out.mkdir(parents=True, exist_ok=True)
        lib.write_json(self.mf_path, self.mf)

    def run(self, books: dict[str, set[int] | None]) -> dict:
        t0 = time.time()
        _copy_code(self.site)
        write_wrangler(self.site / "wrangler.toml", self.project, self.r2_bucket)
        done = []
        for slug, pages in books.items():
            self.say(f"{slug}: {'every read page' if pages is None else f'{len(pages)} pages asked for'}")
            done.append(self.book(slug, pages))
            self.save()
        slugs = [d["slug"] for d in done]
        # every book published so far stays listed (a run for one book does not hide the others)
        prev = lib.read_json(self.data / "books.json", {}) or {}
        listed = {b["slug"]: b for b in prev.get("books", []) if (self.data / b["slug"] / "book.json").exists()}
        for b in viewer.books():
            if b["slug"] in slugs:
                listed[b["slug"]] = b
        allb = [listed[s] for s in sorted(listed)]
        _dump(self.data / "books.json", {"books": allb})
        _dump(self.cloud / "books.json", {"books": [b["slug"] for b in allb]})
        rv = viewer.review()
        keep = {b["slug"] for b in allb}
        shown = {s: set((lib.read_json(self.data / s / "book.json", {}) or {}).get("published") or []) for s in keep}
        items = [it for it in rv["items"] if it["kind"] != "comment" and it["slug"] in keep and it.get("page") in shown[it["slug"]]]
        printed = {s: {str(k): v for k, v in viewer._anchors(s).items()} for s in keep}
        self.n["bytes_json"] += _dump(self.data / "review.json", {"items": items, "books": [b for b in rv["books"] if b["slug"] in keep]
                                                                  + [{"slug": s, "title": listed[s]["title"]} for s in keep if s not in {b["slug"] for b in rv["books"]}],
                                                                  "printed": printed})
        url = self.image_url or ("/fn/img/{path}" if self.images == "proxy" else None)
        if not url:
            url = "cloud/images/{path}"
            self.say("note: no --image-url given; images are looked for at cloud/images/ beside the site (local tests). "
                     "For the real site give the Nextcloud share URL (docs/online.md).")
        _dump(self.site / "public" / "site.json", {"published": lib.now(), "schema": SCHEMA, "books": [{"slug": s} for s in sorted(keep)],
                                                   "function": self.function, "images": {"mode": self.images, "url": url,
                                                   "levels": {"base": BASE_W, "hi_cap": HI_CAP, "max_cap": MAX_CAP, "thumb": THUMB_W}}})
        self.save()
        self.n["seconds"] = round(time.time() - t0, 1)
        self.n["books"] = slugs
        return self.n


# ---- users -----------------------------------------------------------------------------------------------

def hash_password(password: str, iterations: int = 20000) -> str:
    """The form the function checks: pbkdf2$<iterations>$<salt>$<hash> (PBKDF2-HMAC-SHA256). Passwords made here are random
    and long, so a modest count is enough and keeps a login within a free plan's CPU time."""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations, 32)
    return f"pbkdf2${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def check_password(password: str, stored: str) -> bool:
    m = re.fullmatch(r"pbkdf2\$(\d+)\$([A-Za-z0-9+/=_-]+)\$([A-Za-z0-9+/=_-]+)", stored or "")
    if not m:
        return False
    dec = lambda s: base64.urlsafe_b64decode(s.replace("+", "-").replace("/", "_") + "=" * (-len(s) % 4))
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), dec(m.group(2)), int(m.group(1)), 32)
    return secrets.compare_digest(dk, dec(m.group(3)))


# ---- bringing reviewers' files in ------------------------------------------------------------------------

def ledger_path(slug: str) -> Path:
    return lib.source_dir(slug) / "reviews-imported.jsonl"


def ledger(slug: str) -> list[dict]:
    return lib.read_jsonl(ledger_path(slug))


class Store:
    """Where the review files are: a local copy of the Nextcloud folder, or the folder itself over WebDAV."""

    def __init__(self, root: str | None = None, webdav: str | None = None, user: str | None = None, password: str | None = None):
        self.root, self.webdav = (Path(root) if root else None), (webdav.rstrip("/") if webdav else None)
        self.auth = None
        if self.webdav:
            user = user or os.environ.get("NC_USER")
            password = password or os.environ.get("NC_APP_PASSWORD")
            if user:
                self.auth = "Basic " + base64.b64encode(f"{user}:{password or ''}".encode()).decode()

    def _req(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        url = self.webdav + "/" + "/".join(urllib.parse.quote(p) for p in path.split("/"))
        h = dict(headers or {})
        if self.auth:
            h["Authorization"] = self.auth
        return urllib.request.urlopen(urllib.request.Request(url, data=body, method=method, headers=h), timeout=60)

    def list(self, slug: str) -> list[str]:
        if self.root:
            d = self.root / slug / "reviews"
            return sorted(f.name for f in d.glob("*.json")) if d.is_dir() else []
        try:
            r = self._req("PROPFIND", f"{slug}/reviews/", b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>',
                          {"Depth": "1", "Content-Type": "application/xml"})
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return []
            raise lib.FolioError(f"listing {slug}/reviews over WebDAV: {e}")
        xml = r.read().decode()
        names = [urllib.parse.unquote(h.rstrip("/").rsplit("/", 1)[-1]) for h in re.findall(r"<(?:[\w-]+:)?href>([^<]+)</(?:[\w-]+:)?href>", xml)]
        return sorted(n for n in names if n.endswith(".json"))

    def read(self, slug: str, name: str) -> dict:
        if self.root:
            return json.loads((self.root / slug / "reviews" / name).read_text())
        return json.loads(self._req("GET", f"{slug}/reviews/{name}").read())


def _who(user: str) -> str:
    return f"reviewer {user}"


KINDS = ("comment", "fix", "answer", "close", "reopen", "edit", "delete", "send", "settle", "unsettle")


def _check_record(r: dict, slug: str, name: str) -> str | None:
    """What is wrong with a review file, or None. The function checked it when it was written; this checks again, since
    anyone who can write to the folder could have put a file there."""
    if not isinstance(r, dict) or r.get("slug") != slug or r.get("file") != name:
        return "not a review file of this book"
    if not _USER.fullmatch(str(r.get("user") or "")):
        return "no valid user"
    if r.get("kind") not in KINDS:
        return f"unknown kind {r.get('kind')!r}"
    if r.get("kind") == "settle":
        if r.get("action") not in ("as_printed", "fix", "use") or not str(r.get("ref") or "").startswith(slug + "/"):
            return "a settle with no action or no element of this book"
        if not re.fullmatch(r"w-[a-z0-9]{4,24}", str(r.get("wid") or "")):
            return "a settle with no id"
        if r.get("col") and not (isinstance(r.get("held"), str) and r.get("row")):
            return "a settle on a figure says what the cell held when the reviewer looked"
        if not r.get("col") and not re.fullmatch(r"i\d{1,6}", str(r.get("issue") or "")):
            return "a settle is on a figure or on a doubt"
        if not all(isinstance(x, str) and re.fullmatch(r"i\d{1,6}", x) for x in r.get("issues") or []):
            return "issues: doubt ids"
    if r.get("kind") == "unsettle" and not re.fullmatch(r"w-[a-z0-9]{4,24}", str(r.get("id") or "")):
        return "an unsettle names the settle it takes back"
    for k, n in (("text", 4000), ("proposed", 200), ("seen", 500), ("value", 500), ("held", 500)):
        if r.get(k) is not None and (not isinstance(r[k], str) or len(r[k]) > n):
            return f"{k} too long or not text"
    return None


def pull(store: Store, slugs: list[str] | None = None, by: str = "dig-a reviews pull", dry: bool = False, say=print) -> dict:
    """Bring every review file not yet imported into its book, oldest first. Returns counts."""
    if slugs is None:
        slugs = [f.parent.name for f in sorted((lib.home() / "sources").glob("*/source.json"))]
    n = {"comments": 0, "fixes": 0, "doubts": 0, "events": 0, "settled": 0, "cancelled": 0, "skipped": 0, "waiting": 0, "already": 0}
    for slug in slugs:
        slug = lib.source(slug)["slug"]
        done = {r["file"]: r for r in ledger(slug)}
        aliases = {r["wid"]: r["became"]["comment"] for r in done.values() if r.get("wid") and (r.get("became") or {}).get("comment")}
        # every new file is read first: a settle the reviewer took back (an `unsettle` written after it) is never applied (R48)
        todo: list[tuple[str, dict | None]] = []
        for name in store.list(slug):
            if name in done:
                n["already"] += 1
                continue
            if not _FILE.fullmatch(name):
                continue
            try:
                todo.append((name, store.read(slug, name)))
            except Exception as e:
                say(f"{slug} {name}: could not read ({e}); tried again next time")
                n["waiting"] += 1
        settles = {r["wid"]: (name, r) for name, r in todo if isinstance(r, dict) and r.get("kind") == "settle" and r.get("wid")}
        settles.update({r["wid"]: (r["file"], {**(r.get("settle") or {}), "user": r.get("user")})
                        for r in done.values() if r.get("kind") == "settle" and r.get("wid")})
        cancels = {r["id"]: (name, r) for name, r in todo if isinstance(r, dict) and r.get("kind") == "unsettle" and r.get("id")
                   and settles.get(r["id"]) and (settles[r["id"]][1].get("user") == r.get("user")) and name > settles[r["id"]][0]}
        for name, r in todo:
            why = _check_record(r, slug, name)
            if why:
                became = {"skipped": why}
            elif r["kind"] == "settle" and r.get("wid") in cancels:
                became = {"cancelled": f"taken back by the reviewer ({cancels[r['wid']][0]}) before it was brought in"}
            elif r["kind"] == "unsettle":
                became = _unsettle(slug, r, settles, done, cancels, dry)
            else:
                became = _import_one(slug, r, aliases, dry)
            if became is None:          # waits for something not imported yet (an answer to a comment that failed)
                n["waiting"] += 1
                continue
            if "comment" in became and r.get("wid"):
                aliases[r["wid"]] = became["comment"]
            for k, key in (("comment", "comments"), ("fix", "fixes"), ("event", "events"), ("settled", "settled"), ("cancelled", "cancelled"),
                           ("skipped", "skipped")):
                if k in became:
                    n[key] += 1
            n["doubts"] += len(became.get("doubts") or [])
            say(f"{slug} {name}: {r.get('kind')} by {r.get('user')} -> {json.dumps(became, ensure_ascii=False)}")
            if not dry:
                lib.append_jsonl(ledger_path(slug), lambda _: {"file": name, "kind": r.get("kind"), "user": r.get("user"), "wid": r.get("wid"),
                                                               "written": r.get("at"), "imported": lib.now(), "by": by, "became": became,
                                                               **({"settle": {k: r.get(k) for k in _SETTLE_KEYS if r.get(k) is not None}}
                                                                  if r.get("kind") == "settle" else {})})
    return n


def _import_one(slug: str, r: dict, aliases: dict, dry: bool) -> dict | None:
    who = _who(r["user"])
    kind = r["kind"]
    if kind == "comment":
        d = {"text": r.get("text") or "", "page": r.get("page"), "by": who, "send": bool(r.get("send"))}
        for k in ("ref", "row", "col", "box", "targets", "label"):
            if r.get(k) is not None:
                d[k] = r[k]
        if dry:
            return {"comment": "(new)"}
        try:
            c = viewer.add_comment(slug, d)
        except viewer.Bad as e:         # what it pointed at is gone: kept as a comment on the page, saying so
            where = r.get("ref") and "/".join(x for x in (r.get("ref"), r.get("row"), r.get("col")) if x)
            try:
                c = viewer.add_comment(slug, {"text": f"[online, on {where or 'a place'} that is no longer there: {e}] {d['text']}",
                                              "page": r.get("page"), "by": who, "send": d["send"]})
            except viewer.Bad as e2:
                return {"skipped": f"cannot be placed: {e2}"}
        out = {"comment": c["id"]}
        if r.get("doubt") and r.get("ref"):     # a doubt on what it points at, under the reviewer's name ("... comment": a
            # proposed fix by the same reviewer on the same cell stays a doubt of its own, found_by "reviewer NAME")
            ds = []
            for t in (r.get("targets") or [r]):
                if not t.get("ref"):
                    continue
                try:
                    iss = Element(lib.Ref.parse(t["ref"])).must_exist().issue(t.get("row"), t.get("col"),
                                                                              f"comment {c['id']} from {who} (online viewer): {d['text']}", who, found_by=f"{who} comment")
                except lib.FolioError:
                    continue
                if iss:
                    ds.append(f"{t['ref']}:{iss['id']}")
            out["doubts"] = ds
        return out
    if kind == "settle":
        return _settle(slug, r, dry)
    if kind == "fix":
        if dry:
            return {"fix": "(new doubt)"}
        try:
            el = Element(lib.Ref.parse(r["ref"])).must_exist()
            st = el.state()
        except (lib.FolioError, KeyError, TypeError) as e:
            return {"skipped": f"no such element: {e}"}
        if r.get("row") not in st["rows"] or r.get("col") not in {c["id"] for c in st["columns"]}:
            return {"skipped": f"{r.get('ref')} has no cell {r.get('row')}/{r.get('col')} now"}
        now_v = st["rows"][r["row"]].get(r["col"])
        reason = (f"{who} proposes {r['proposed']!r} for this cell (online viewer, {str(r.get('at'))[:16]}); they read on the scan: {r['seen']!r}."
                  f" The cell held {r.get('value')!r} when they looked" + (f", {now_v!r} now" if now_v != r.get("value") else "") + "."
                  + (f" Their note: {r['text']}" if r.get("text") else "") + " Settle it against the print.")
        iss = el.issue(r["row"], r["col"], reason, who, found_by=who,
                       detail={"proposed": r["proposed"], "seen": r["seen"], "value_then": r.get("value"), "online": r["file"], "note": r.get("text")})
        if iss is None:                 # this reviewer has an open doubt on the cell already: the proposal is kept as a comment
            c = viewer.add_comment(slug, {"text": f"Proposed fix: {r['proposed']}. The scan shows: {r['seen']}." + (f" {r['text']}" if r.get("text") else ""),
                                          "page": el.ref.page, "by": who, "ref": r["ref"], "row": r["row"], "col": r["col"]})
            return {"fix": "kept as a comment: an open doubt by this reviewer is on the cell already", "comment": c["id"]}
        return {"fix": f"{r['ref']}:{iss['id']}", "doubts": [f"{r['ref']}:{iss['id']}"]}
    # answer, close, reopen, edit, delete, send: on a comment of the book, or one made online and imported before
    cid = aliases.get(r.get("id"), r.get("id"))
    if not cid or not re.fullmatch(r"c\d+", cid):
        return None if str(r.get("id", "")).startswith("w-") else {"skipped": f"no comment {r.get('id')!r}"}
    c = next((x for x in viewer.comments(slug) if x["id"] == cid), None)
    if c is None:
        return {"skipped": f"{slug} has no comment {cid} (deleted?)"}
    if kind in ("edit", "delete") and c.get("by") != who:
        return {"skipped": f"{who} can edit or delete only their own comments ({cid} is {c.get('by')}'s)"}
    if dry:
        return {"event": f"{kind} {cid}"}
    try:
        viewer.answer_comment(slug, cid, r.get("text"), who, kind)
    except viewer.Bad as e:
        return {"skipped": str(e)}
    return {"event": f"{kind} {cid}"}


# ---- R48: a reviewer's decision on a figure, made online --------------------------------------------------

_SETTLE_KEYS = ("ref", "row", "col", "issue", "action", "value", "held", "issues", "at")     # kept in the ledger: an unsettle after the pull names it
_SAID = {"as_printed": "the print reads what the table holds", "fix": "the print reads another value", "use": "take the suggested value"}


def _chose(r: dict) -> str:
    """What the reviewer chose, in words for the comment kept when it cannot be applied."""
    if not r.get("col"):
        return f"the doubt {r.get('issue')} on this line or table: right as printed"
    v, held = r.get("value"), r.get("held")
    if r["action"] == "as_printed":
        return f"right as printed: the print reads {v or held!r}"
    if r["action"] == "fix":
        return f"the print reads {v!r} (the cell held {held!r})"
    return f"take the suggested value {v!r} for the held {held!r}"


def _settle(slug: str, r: dict, dry: bool) -> dict:
    """A settle written online, applied as the local viewer applies it (viewer.settle_cell) under the reviewer's name, but only if the
    book still holds what the reviewer saw: the cell's value, and the doubts they saw open still open (none settled since). Otherwise
    nothing is overwritten: their answer is kept as a comment on the cell, saying what they chose and what the cell holds now."""
    who = _who(r["user"])
    ref, row, col = r["ref"], r.get("row"), r.get("col")
    try:
        el = Element(lib.Ref.parse(ref)).must_exist()
        st = el.state()
    except (lib.FolioError, KeyError, TypeError, ValueError) as e:
        return {"skipped": f"no such element: {e}"}
    why = None
    if col:
        if row not in st["rows"] or col not in st["rows"][row]:
            return {"skipped": f"{ref} has no cell {row}/{col} now"}
        now = st["rows"][row][col]
        closed = [i for i in r.get("issues") or [] if i in st["issues"] and not st["issues"][i]["open"]]
        if now != r.get("held"):
            why = f"the cell held {r.get('held')!r} when they looked and holds {now!r} now"
        elif closed:
            outs = ", ".join(f"{i} {st['issues'][i].get('outcome') or 'settled'}" for i in closed)
            why = f"the doubt they answered was settled since ({outs})"
        elif r["action"] == "use" and not viewer._on_cell(el, row, col):
            why = "no doubt is open on the cell now"
    else:
        iss = st["issues"].get(r.get("issue"))
        if not iss or iss.get("col"):
            return {"skipped": f"{ref} has no doubt {r.get('issue')} on a line or the table"}
        row = iss.get("row")             # the comment, if any, goes on the doubt's line
        if not iss["open"]:
            why = f"the doubt was settled since ({iss.get('outcome') or 'settled'})"
    if why is None:
        if dry:
            return {"settled": f"(would apply: {r['action']})"}
        d = {"ref": ref, "action": r["action"], "by": who}
        if col:
            d.update(row=row, col=col, value=r.get("value") if r["action"] != "as_printed" or r.get("value") else r.get("held"),
                     expect=r.get("held"), ocr_differs=bool(r.get("ocr_differs")))
        else:
            d["issue"] = r["issue"]
        try:
            res = viewer.settle_cell(slug, d)
        except viewer.Bad as e:
            why = f"it could not be applied: {e}"
        else:
            ids = res.get("settled") or res.get("decided") or []
            return {"settled": f"{ref}{'/' + row + '/' + col if col else ''}: {r['action']}",
                    "issues": ids, **({"before": res["before"], "value": res.get("value")} if r["action"] == "fix" else {})}
    if dry:
        return {"kept": f"(as a comment: {why})"}
    text = (f"[online decision not applied: {why}] {who} chose {_chose(r)} ({_SAID[r['action']]}), in the online viewer "
            f"on {str(r.get('at'))[:16]}." + (f" Their note: {r['text']}" if r.get("text") else "") + " Look at the print again.")
    c = viewer.add_comment(slug, {"text": text[:4000], "page": int(ref.split("/")[1][1:]), "by": who, "ref": ref,
                                  **({"row": row, "col": col} if col else ({"row": row} if row else {}))})
    return {"comment": c["id"], "kept": why}


def _unsettle(slug: str, r: dict, settles: dict, done: dict, cancels: dict, dry: bool) -> dict:
    """The reviewer takes back a settle of theirs. Before it was brought in, the settle is simply never applied (pull: `cancels`);
    once applied, it is not undone by itself (an agent or a person may have built on it since): it is kept as a comment on the cell."""
    sid = r.get("id")
    s = settles.get(sid)
    if not s or s[1].get("user") != r.get("user"):
        return {"skipped": f"no settle {sid!r} of {_who(r.get('user') or '?')} to take back"}
    sname, srec = s
    if cancels.get(sid, (None,))[0] == r["file"] and sname not in done:
        return {"takes_back": f"{sname}, before it was brought in: never applied"}
    if sname not in done:                # taken back by an earlier unsettle already
        return {"event": f"{sid} was taken back already"}
    applied = (done[sname].get("became") or {}).get("settled")
    if not applied:
        return {"event": f"{sid} was not applied ({json.dumps(done[sname].get('became'), ensure_ascii=False)[:200]}): nothing to take back"}
    if dry:
        return {"comment": "(new)"}
    ref, row, col = srec["ref"], srec.get("row"), srec.get("col")
    text = (f"[online] {_who(r['user'])} takes back their decision on this figure ({_chose(srec)}), made on {str(srec.get('at'))[:16]}; "
            f"it was brought into the book before they took it back ({applied}). Look at the print again." + (f" Their note: {r['text']}" if r.get("text") else ""))
    c = viewer.add_comment(slug, {"text": text[:4000], "page": int(ref.split("/")[1][1:]), "by": _who(r["user"]), "ref": ref,
                                  **({"row": row, "col": col} if col else {})})
    return {"comment": c["id"], "takes_back": applied}
