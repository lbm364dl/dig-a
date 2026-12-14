"""The store push of `dig-a publish --live` outlives the login token read before the build (401 at the push, three times on
2026-11-30, after a build of up to two hours): the token is read again before the push, a 401 refreshes it once, and a push that
fails all the same is made again alone (`--store-only`), never by building everything again."""
import io
import json
import urllib.error

import pytest

from diga import cli, lib, live
from tests.test_diga import library, run  # noqa: F401  (the fixture)


def _r2(tmp_path, tokens):
    s = object.__new__(live.R2)
    s.bucket, s.site, s.account, s.token = "b", tmp_path, "a" * 32, tokens.pop(0)
    s._whoami = lambda: ""
    s._wrangler_token = lambda: tokens.pop(0)
    return s


def test_a_request_refused_401_refreshes_the_token_once_and_is_made_again(tmp_path, monkeypatch):
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    seen = []

    def urlopen(req, timeout=None):
        seen.append(req.headers["Authorization"])
        if req.headers["Authorization"] == "Bearer old":
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))
        return io.BytesIO(b"ok")
    monkeypatch.setattr(live.urllib.request, "urlopen", urlopen)
    s = _r2(tmp_path, ["old", "new"])
    assert s._req("PUT", "objects/x", b"1").read() == b"ok"
    assert seen == ["Bearer old", "Bearer new"] and s.token == "new"
    s.token = "old"                       # refused again after the refresh: said, not looped
    s._wrangler_token = lambda: "old"
    with pytest.raises(urllib.error.HTTPError):
        s._req("GET", "objects/x")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "mine")
    s.token = "mine"
    s.refresh()
    assert s.token == "mine"              # the user's own token stays


class Store:
    def __init__(self, objects):
        self.objects, self.put_keys = dict(objects), []

    def list(self):
        return {k: {"etag": "x", "size": -1} for k in self.objects}

    def get(self, key):
        return self.objects.get(key)

    def put(self, key, data):
        self.put_keys.append(key)
        self.objects[key] = data

    def refresh(self):
        pass


def test_store_only_pushes_the_built_tree_and_keeps_the_comments_written_online_since(library, tmp_path, monkeypatch):  # noqa: F811
    out = tmp_path / "out"
    (out / "site").mkdir(parents=True)
    cloud = out / "cloud" / "book"
    cloud.mkdir(parents=True)
    (cloud / "comments.json").write_text(json.dumps({"comments": [{"id": "c1"}]}), encoding="utf-8")
    (out / "cloud" / "books.json").write_text("[]", encoding="utf-8")
    store = Store({"book/comments.json": json.dumps({"comments": [{"id": "c1"}, {"id": "c2", "text": "online since"}]}).encode()})
    monkeypatch.setattr(live, "R2", lambda bucket, site: store)
    built = []
    from diga import online
    monkeypatch.setattr(online, "Publisher",
                        lambda *a, **k: built.append(1))
    assert run("publish", str(out), "--books", "book", "--live", "--store-only", "--r2-bucket", "b") == 0
    assert not built                                                   # no build, no import
    assert sorted(store.put_keys) == ["book/comments.json", "books.json"]
    assert [c["id"] for c in json.loads(store.objects["book/comments.json"])["comments"]] == ["c1", "c2"]


def test_a_push_that_fails_after_the_build_says_how_to_push_alone(library, tmp_path, monkeypatch):  # noqa: F811
    from diga import online
    out = tmp_path / "out"
    (out / "site").mkdir(parents=True)
    store = Store({})
    monkeypatch.setattr(live, "R2", lambda bucket, site: store)
    monkeypatch.setattr(live, "reconcile", lambda *a, **k: {"listed": {}, "only_online": {}})
    monkeypatch.setattr(live, "deploy", lambda *a, **k: "https://x.pages.dev")

    def fail(*a, **k):
        raise urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(b""))
    monkeypatch.setattr(live, "upload", fail)

    class P:
        def __init__(self, *a, **k):
            pass

        def run(self, books):
            return {"books": list(books)}
    monkeypatch.setattr(online, "Publisher", P)
    with pytest.raises(lib.DigaError, match="--store-only"):
        cli.cmd_publish(cli.parser().parse_args(["publish", str(out), "--books", "book", "--live", "--r2-bucket", "b"]))
