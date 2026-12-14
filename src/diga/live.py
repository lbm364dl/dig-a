"""The whole of a publish, in one go (R100): `dig-a publish OUT … --live`.

A publish writes each book's comments from this computer, so what reviewers wrote online since the last one must come in first; and
after it the site is deployed and the store given what changed. Done by hand, a step is forgotten (2026-11-18: the reviewers' files
were not looked at). In order:

  1. the store is listed; the reviewers' files (`<slug>/reviews/*.json`) are fetched and imported (`online.pull`: comments, proposed
     fixes and doubts enter the books under the reviewer's name, a figure settled online is settled as in the local viewer when the
     book still holds what the reviewer saw (else kept as a comment); a file imported before is skipped);
  2. each book's online `comments.json` is compared with the comments known here: a comment that is only online after step 1 is
     kept (it goes into the published file as it is) and said, for the coordinator to look at;
  3. the site and the store tree are written (Publisher);
  4. the site is deployed (`npx wrangler pages deploy` in OUT/site);
  5. the store gets what differs from it: page images, books.json and each book's comments.json (never the reviewers' files, never a
     delete). The login token is read again first (the build can outlast it), and a request refused 401 refreshes it once. A push
     that fails all the same is made again alone, without the build: `dig-a publish OUT --live --store-only --r2-bucket BUCKET`.

The store is a Cloudflare R2 bucket, reached with the account `wrangler` is logged in to (its token is read from wrangler's own
config after `wrangler whoami` has refreshed it; nothing is stored by dig-a).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import lib

API = "https://api.cloudflare.com/client/v4"


class R2:
    def __init__(self, bucket: str, site: Path, account: str | None = None):
        self.bucket, self.site = bucket, site
        out = self._whoami()
        self.account = account or os.environ.get("CLOUDFLARE_ACCOUNT_ID") or (re.search(r"\b([0-9a-f]{32})\b", out) or [None, None])[1]
        if not self.account:
            raise lib.DigaError("no Cloudflare account found: `npx wrangler login` in " + str(site) + ", or set CLOUDFLARE_ACCOUNT_ID")
        self.token = os.environ.get("CLOUDFLARE_API_TOKEN") or self._wrangler_token()

    def _whoami(self) -> str:
        """`wrangler whoami`, which refreshes wrangler's own login token when it has expired."""
        return subprocess.run(["npx", "wrangler", "whoami"], cwd=self.site, capture_output=True, text=True, timeout=180).stdout

    def refresh(self) -> None:
        """The login token read again, refreshed first: wrangler's token lives about an hour and a publish can build for longer, so
        the token read before the build may have expired at the store push (401). A token given in CLOUDFLARE_API_TOKEN is the
        user's own and stays."""
        if os.environ.get("CLOUDFLARE_API_TOKEN"):
            return
        self._whoami()
        self.token = self._wrangler_token()

    @staticmethod
    def _wrangler_token() -> str:
        for p in (Path.home() / ".config/.wrangler/config/default.toml", Path.home() / ".wrangler/config/default.toml"):
            if p.is_file():
                m = re.search(r'oauth_token\s*=\s*"([^"]+)"', p.read_text(encoding="utf-8"))
                if m:
                    return m.group(1)
        raise lib.DigaError("wrangler is not logged in (no token in its config): `npx wrangler login`")

    def _req(self, method: str, path: str, body: bytes | None = None, again: bool = True):
        req = urllib.request.Request(f"{API}/accounts/{self.account}/r2/buckets/{self.bucket}/{path}", data=body, method=method,
                                     headers={"Authorization": f"Bearer {self.token}"})
        try:
            return urllib.request.urlopen(req, timeout=120)
        except urllib.error.HTTPError as e:
            if e.code != 401 or not again:
                raise
        self.refresh()                  # the session expired meanwhile: refreshed once, the request made again
        return self._req(method, path, body, again=False)

    def list(self) -> dict:
        """{key: {etag, size}} of every object of the bucket."""
        out, cur = {}, ""
        for _ in range(500):
            d = json.loads(self._req("GET", "objects?per_page=1000" + (f"&cursor={urllib.parse.quote(cur)}" if cur else "")).read())
            if not d.get("success"):
                raise lib.DigaError(f"listing the bucket {self.bucket}: {str(d.get('errors'))[:300]}")
            for o in d["result"]:
                out[o["key"]] = {"etag": o.get("etag"), "size": o.get("size")}
            cur = (d.get("result_info") or {}).get("cursor") or ""
            if not cur:
                break
        return out

    def get(self, key: str) -> bytes | None:
        try:
            return self._req("GET", "objects/" + urllib.parse.quote(key, safe="/")).read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    def put(self, key: str, data: bytes) -> None:
        self._req("PUT", "objects/" + urllib.parse.quote(key, safe="/"), data).read()


def local_comment_ids(slug: str) -> set:
    from . import viewer
    return {c["id"] for c in viewer.comments(slug)}


def reconcile(store, out: Path, books: list[str], say=print, dry: bool = False) -> dict:
    """Steps 1 and 2: the reviewers' work comes in. {listed, review_files, imported: {...}, only_online: {slug: [comment]}}"""
    from . import online
    listed = store.list()
    inbox = out / "reviews-in"
    rev = [k for k in listed if re.fullmatch(r"[^/]+/reviews/[^/]+\.json", k)]
    for k in rev:
        f = inbox / k
        if not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(store.get(k) or b"{}")
    n = online.pull(online.Store(str(inbox)), None, by="dig-a publish --live", dry=dry, say=say) if rev else {}
    only: dict = {}
    for slug in books:
        key = f"{slug}/comments.json"
        if key not in listed:
            continue
        try:
            theirs = json.loads(store.get(key) or b"{}").get("comments") or []
        except Exception:          # noqa: BLE001  (an online file that cannot be read is said, not overwritten silently)
            say(f"  {key} online cannot be read: left as it is, not uploaded over")
            only[slug] = [{"id": "(unreadable file)"}]
            continue
        mine = local_comment_ids(slug)
        extra = [c for c in theirs if c.get("id") not in mine]
        if extra:
            only[slug] = extra
            say(f"  {slug}: {len(extra)} comments are only online after the import ({', '.join(str(c.get('id')) for c in extra[:8])}): kept in the "
                "published file; look at them (dig-a comments, docs/online.md)")
    say(f"reviewers' work: {len(rev)} files in the store"
        + (f"; imported {n.get('comments', 0)} comments, {n.get('fixes', 0)} proposed fixes, {n.get('doubts', 0)} doubts, "
           f"{n.get('events', 0)} answers, {n.get('settled', 0)} figures settled (R48), {n.get('cancelled', 0)} settles taken back; "
           f"{n.get('already', 0)} imported before" if n else "")
        + (f"; comments only online: {sum(len(v) for v in only.values())}" if only else "; every online comment is known here"))
    return {"listed": listed, "review_files": len(rev), "imported": n, "only_online": only}


def upload(store, cloud: Path, listed: dict, only_online: dict, say=print, dry: bool = False) -> dict:
    """Step 5: what differs from the store goes up (images, books.json, comments.json with the comments that are only online kept)."""
    n = {"images": 0, "other": 0, "same": 0, "kept_online": 0}
    for f in sorted(p for p in cloud.rglob("*") if p.is_file()):
        key = f.relative_to(cloud).as_posix()
        if "/reviews/" in key:
            continue
        data = f.read_bytes()
        if key.endswith("/comments.json"):
            slug = key.split("/")[0]
            extra = [c for c in only_online.get(slug, []) if c.get("id") != "(unreadable file)"]
            if any(c.get("id") == "(unreadable file)" for c in only_online.get(slug, [])):
                continue
            if extra:
                d = json.loads(data)
                d["comments"] = list(d.get("comments") or []) + extra
                data = json.dumps(d, ensure_ascii=False).encode()
                n["kept_online"] += len(extra)
        have = listed.get(key)
        if have and have.get("size") == len(data) and str(have.get("etag") or "").strip('"') == hashlib.md5(data).hexdigest():
            n["same"] += 1
            continue
        if not dry:
            store.put(key, data)
        n["images" if key.startswith("images/") else "other"] += 1
    say(f"store: {n['images']} images and {n['other']} other files {'would be ' if dry else ''}uploaded, {n['same']} already there"
        + (f"; {n['kept_online']} comments that are only online kept" if n["kept_online"] else ""))
    return n


def only_online_in_built(store, cloud: Path, listed: dict, books: list[str], say=print) -> dict:
    """For a store push alone (`--store-only`, no build): {slug: [comment]} of the comments online that the built comments.json in
    `cloud` lacks. They are kept in what goes up, as `reconcile` keeps the comments only online: a push of an older build never
    drops a comment written online since."""
    only: dict = {}
    for slug in books:
        key = f"{slug}/comments.json"
        if key not in listed:
            continue
        try:
            theirs = json.loads(store.get(key) or b"{}").get("comments") or []
        except Exception:          # noqa: BLE001  (as reconcile: an online file that cannot be read is not uploaded over)
            only[slug] = [{"id": "(unreadable file)"}]
            continue
        f = cloud / key
        mine = {c.get("id") for c in (json.loads(f.read_text(encoding="utf-8")).get("comments") or [])} if f.is_file() else set()
        extra = [c for c in theirs if c.get("id") not in mine]
        if extra:
            only[slug] = extra
            say(f"  {slug}: {len(extra)} comments online are not in the built file: kept in what goes up")
    return only


PAGES_MAX_FILES = 20000      # Cloudflare Pages takes at most this many files in one deploy


def deploy(site: Path, say=print) -> str:
    n = sum(1 for f in (site / "public").rglob("*") if f.is_file())
    if n > PAGES_MAX_FILES:
        big = sorted(((sum(1 for f in d.rglob("*") if f.is_file()), d.name) for d in (site / "public" / "data").iterdir() if d.is_dir()), reverse=True)[:3]
        raise lib.DigaError(f"not deployed: the site has {n:,} files and Cloudflare Pages takes {PAGES_MAX_FILES:,}. Most are in "
                             + ", ".join(f"{b} ({k:,})" for k, b in big) + ". Files left from an older publish go when that book is published again.")
    from . import online
    left = online.per_part_left(site / "public")
    if left:
        raise lib.DigaError(f"not deployed: {len(left)} pages are still one file per part (e.g. {left[0].relative_to(site / 'public')}), "
                             "which the site does not read. Publish again: it puts every listed book's parts in page bundles.")
    say(f"deploying {n:,} files (Cloudflare Pages takes {PAGES_MAX_FILES:,})")
    r = subprocess.run(["npx", "wrangler", "pages", "deploy", "--branch", "main", "--commit-dirty=true"], cwd=site, capture_output=True, text=True, timeout=1800)
    m = re.search(r"https://\S+\.pages\.dev", r.stdout + r.stderr)
    if r.returncode or not m:
        raise lib.DigaError("the deploy failed: " + (r.stdout + r.stderr).strip()[-600:])
    say(f"deployed: {m.group(0)}")
    return m.group(0)
