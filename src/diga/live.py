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
     delete).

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
        out = subprocess.run(["npx", "wrangler", "whoami"], cwd=site, capture_output=True, text=True, timeout=180).stdout     # refreshes the token
        self.account = account or os.environ.get("CLOUDFLARE_ACCOUNT_ID") or (re.search(r"\b([0-9a-f]{32})\b", out) or [None, None])[1]
        if not self.account:
            raise lib.FolioError("no Cloudflare account found: `npx wrangler login` in " + str(site) + ", or set CLOUDFLARE_ACCOUNT_ID")
        self.token = os.environ.get("CLOUDFLARE_API_TOKEN") or self._wrangler_token()

    @staticmethod
    def _wrangler_token() -> str:
        for p in (Path.home() / ".config/.wrangler/config/default.toml", Path.home() / ".wrangler/config/default.toml"):
            if p.is_file():
                m = re.search(r'oauth_token\s*=\s*"([^"]+)"', p.read_text())
                if m:
                    return m.group(1)
        raise lib.FolioError("wrangler is not logged in (no token in its config): `npx wrangler login`")

    def _req(self, method: str, path: str, body: bytes | None = None):
        req = urllib.request.Request(f"{API}/accounts/{self.account}/r2/buckets/{self.bucket}/{path}", data=body, method=method,
                                     headers={"Authorization": f"Bearer {self.token}"})
        return urllib.request.urlopen(req, timeout=120)

    def list(self) -> dict:
        """{key: {etag, size}} of every object of the bucket."""
        out, cur = {}, ""
        for _ in range(500):
            d = json.loads(self._req("GET", "objects?per_page=1000" + (f"&cursor={urllib.parse.quote(cur)}" if cur else "")).read())
            if not d.get("success"):
                raise lib.FolioError(f"listing the bucket {self.bucket}: {str(d.get('errors'))[:300]}")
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


def deploy(site: Path, say=print) -> str:
    r = subprocess.run(["npx", "wrangler", "pages", "deploy", "--branch", "main", "--commit-dirty=true"], cwd=site, capture_output=True, text=True, timeout=1800)
    m = re.search(r"https://\S+\.pages\.dev", r.stdout + r.stderr)
    if r.returncode or not m:
        raise lib.FolioError("the deploy failed: " + (r.stdout + r.stderr).strip()[-600:])
    say(f"deployed: {m.group(0)}")
    return m.group(0)
