"""The viewer online (R31): publish, the function (with a fake WebDAV, under node) and reviews pull, on the made-up book."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from diga import lib, online, viewer
from diga.element import Element
from tests.test_diga import library, run  # noqa: F401  (the fixture)

ROOT = Path(__file__).resolve().parent.parent


def test_publish_writes_the_site_and_is_incremental(library, tmp_path):
    out = tmp_path / "out"
    assert run("publish", str(out), "--image-url", "https://cloud.test/public.php/dav/files/TOKEN/{path}") == 0
    pub = out / "site" / "public"
    html = (pub / "index.html").read_text(encoding="utf-8")
    assert '<script src="static.js?v=' in html and "DIGA_STATIC.install()" in html
    assert html.index("static.js") < html.index('"use strict"')        # before the viewer's own script
    site = json.loads((pub / "site.json").read_text(encoding="utf-8"))
    assert site["images"]["url"].endswith("{path}") and site["books"] == [{"slug": "book"}]
    assert json.loads((pub / "data" / "books.json").read_text(encoding="utf-8"))["books"][0]["slug"] == "book"
    b = json.loads((pub / "data" / "book" / "book.json").read_text(encoding="utf-8"))
    assert b["published"] == [1] and b["pages"][0]["w"] > 0
    pg = json.loads((pub / "data" / "book" / "p0001.json").read_text(encoding="utf-8"))
    assert pg["elements"][0]["ref"] == "book/p1/t7" and pg["_img"]["base"] > 0 and "_coverage" in pg
    el = json.loads((pub / "data" / "book" / "p0001.parts.json").read_text(encoding="utf-8"))["t7"]
    assert el["ref"] == "book/p1/t7" and "_cells" in el and "_rows" in el
    assert (out / "cloud" / "images" / "book" / "p0001.jpg").read_bytes()[:2] == b"\xff\xd8"
    assert json.loads((out / "cloud" / "books.json").read_text(encoding="utf-8")) == {"books": ["book"]}
    assert json.loads((out / "cloud" / "book" / "comments.json").read_text(encoding="utf-8"))["imported"] == []
    for f in ("lib/handler.js", "functions/fn/[[path]].js", "functions/_middleware.js", "api/fn.js", "vercel.json", "wrangler.toml", "dev.mjs"):
        assert (out / "site" / f).exists(), f
    assert not list((out / "site").rglob("*.dev.vars"))             # no secret is ever written into the site
    # nothing changed: nothing written again
    n = online.Publisher(out, image_url="x/{path}", say=lambda *a: None).run({"book": None})
    assert (n["elements"], n["elements_kept"], n["pages"], n["images"]) == (0, 1, 0, 0)
    # one element changed: only it and its page
    assert run("flag", "book/p1/t7/r002/maize", "--reason", "looks odd", "--why", "faint") == 0
    n = online.Publisher(out, image_url="x/{path}", say=lambda *a: None).run({"book": None})
    assert (n["elements"], n["pages"], n["images"]) == (1, 1, 0)
    assert "r002|maize" in json.loads((pub / "data" / "book" / "p0001.parts.json").read_text(encoding="utf-8"))["t7"]["doubts"]


def test_parse_books_and_page_ranges(library):
    assert online.parse_books(None) == {"book": None}
    assert online.parse_books(["book:1-3,7"]) == {"book": {1, 2, 3, 7}}


def test_password_hash_round_trip():
    h = online.hash_password("s3cret-pass")
    assert h.startswith("pbkdf2$20000$") and online.check_password("s3cret-pass", h) and not online.check_password("other", h)


def _review(root, name, **rec):
    d = root / "book" / "reviews"
    d.mkdir(parents=True, exist_ok=True)
    rec = {"v": 1, "slug": "book", "file": name, "at": "2026-11-12T10:00:00Z", **rec}
    (d / name).write_text(json.dumps(rec), encoding="utf-8")
    return rec


def test_reviews_pull_imports_once(library, tmp_path, capsys):
    nc = tmp_path / "nc"
    _review(nc, "20261112T100000000Z-anna-aaaaaa.json", kind="comment", user="anna", page=1, ref="book/p1/t7", row="r002", col="maize",
            text="the scan shows 200", doubt=True, send=True, wid="w-aaaaaa")
    _review(nc, "20261112T100001000Z-anna-bbbbbb.json", kind="fix", user="anna", page=1, ref="book/p1/t7", row="r002", col="maize",
            proposed="200", seen="200", value="260", text="a clear 2", wid="w-bbbbbb")
    _review(nc, "20261112T100002000Z-ben-cccccc.json", kind="answer", user="ben", id="w-aaaaaa", text="agreed")
    _review(nc, "20261112T100003000Z-ben-dddddd.json", kind="edit", user="ben", id="w-aaaaaa", text="not his to edit")
    _review(nc, "20261112T100004000Z-anna-eeeeee.json", kind="edit", user="anna", id="w-aaaaaa", text="the scan shows 200, not 260")
    _review(nc, "20261112T100005000Z-anna-ffffff.json", kind="comment", user="anna", page=1, text="two places at once",
            targets=[{"ref": "book/p1/t7", "row": "r001", "col": "rice"}, {"box": [10, 10, 200, 60], "label": "the title"}], wid="w-ffffff")
    _review(nc, "20261112T100006000Z-anna-gggggg.json", kind="fix", user="anna", page=1, ref="book/p1/t7", row="r999", col="maize",
            proposed="1", seen="1", wid="w-gggggg")
    (nc / "book" / "reviews" / "notes.txt").write_text("not a review file", encoding="utf-8")
    assert run("reviews", "pull", "--from", str(nc), "--by", "maintainer") == 0
    cs = {c["id"]: c for c in viewer.comments("book")}
    c1 = cs["c001"]
    assert c1["by"] == "reviewer anna" and c1["text"] == "the scan shows 200, not 260" and c1["queued"] is False
    assert [a["text"] for a in c1["answers"]] == ["agreed"]          # ben's answer, not ben's edit
    assert len(cs["c002"].get("targets") or []) == 2
    st = Element(lib.Ref.parse("book/p1/t7")).state()
    found = {i["found_by"]: i for i in st["issues"].values() if i["open"]}
    fix = [i for i in st["issues"].values() if (i.get("detail") or {}).get("proposed") == "200"][0]
    assert fix["found_by"] == "reviewer anna" and fix["row"] == "r002" and fix["col"] == "maize" and "'200'" in fix["reason"]
    assert "reviewer anna" in found and "reviewer anna comment" in found      # the comment's doubt and the proposal, each its own
    led = online.ledger("book")
    assert len(led) == 7
    assert {r["file"]: r["became"] for r in led}["20261112T100003000Z-ben-dddddd.json"]["skipped"].startswith("reviewer ben can edit")
    assert "no cell" in {r["file"]: r["became"] for r in led}["20261112T100006000Z-anna-gggggg.json"]["skipped"]
    before = (lib.source_dir("book") / "comments.jsonl").read_text(encoding="utf-8")
    capsys.readouterr()
    assert run("reviews", "pull", "--from", str(nc)) == 0                 # a second pull does nothing
    assert "7 imported before" in capsys.readouterr().out
    assert (lib.source_dir("book") / "comments.jsonl").read_text(encoding="utf-8") == before
    # what publish tells the online copy: the files already in the book, and which comment each online id became
    out = tmp_path / "out"
    assert run("publish", str(out), "--no-images") == 0
    cj = json.loads((out / "cloud" / "book" / "comments.json").read_text(encoding="utf-8"))
    assert len(cj["imported"]) == 7 and cj["aliases"]["w-aaaaaa"] == "c001"


def test_reviews_user_prints_a_line_the_function_reads(capsys):
    assert run("reviews", "user", "anna") == 0
    o = capsys.readouterr()
    line = o.out.strip()
    assert line.startswith("anna:pbkdf2$")
    pw = o.err.strip().rsplit(" ", 1)[-1]
    assert online.check_password(pw, line.split(":", 1)[1])
    assert run("reviews", "user", "Bad Name") == 1


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_function_with_a_fake_webdav():
    env = {**os.environ, "DIGA_TEST_HASH": online.hash_password("pw-anna-1")}
    r = subprocess.run(["node", str(ROOT / "tests" / "online_handler.test.mjs")], capture_output=True, text=True, timeout=120, env=env)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_function_with_a_fake_r2_bucket():
    env = {**os.environ, "DIGA_TEST_HASH": online.hash_password("pw-anna-1")}
    r = subprocess.run(["node", str(ROOT / "tests" / "online_r2.test.mjs")], capture_output=True, text=True, timeout=120, env=env)
    assert r.returncode == 0 and "r2 ok" in r.stdout, r.stdout + r.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
@pytest.mark.parametrize("f", ["static.js", "dev.mjs", "lib/handler.js", "cloudflare/functions/fn/[[path]].js", "vercel/api/fn.js"])
def test_online_scripts_parse(f, tmp_path):
    src = ROOT / "src" / "diga" / "web" / f
    dst = tmp_path / (Path(f).stem + (".mjs" if f != "static.js" else ".js"))
    dst.write_text(src.read_text(encoding="utf-8"))
    r = subprocess.run(["node", "--check", str(dst)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def test_wrangler_config_names_the_project_and_binds_the_bucket(tmp_path):
    w = tmp_path / "wrangler.toml"
    shutil.copy(ROOT / "src" / "diga" / "web" / "cloudflare" / "wrangler.toml", w)
    online.write_wrangler(w, "my-viewer", "dig-a-store")
    import tomllib
    cfg = tomllib.loads(w.read_text(encoding="utf-8"))
    assert cfg["name"] == "my-viewer" and cfg["r2_buckets"] == [{"binding": "DIGA_BUCKET", "bucket_name": "dig-a-store"}]
    with pytest.raises(lib.DigaError, match="lower-case"):
        online.write_wrangler(w, None, "Bad_Name")


def test_a_book_left_one_file_per_part_is_bundled_when_another_is_published(library, tmp_path):
    """Publishing one book must not leave another in the old layout, which the site no longer reads (judge 20261123T151231)."""
    from diga import live
    out = tmp_path / "out"
    assert run("publish", str(out), "--image-url", "x/{path}") == 0
    old = out / "site" / "public" / "data" / "other"
    (old / "p0003").mkdir(parents=True)
    (old / "p0003" / "t1.json").write_text('{"ref": "other/p3/t1"}')
    (old / "p0003" / "t1.readings.json").write_text('{"r2": {"rows": []}}')
    (old / "book.json").write_text('{"slug": "other"}')
    with pytest.raises(lib.DigaError, match="one file per part"):
        live.deploy(out / "site", say=lambda *a: None)
    online.Publisher(out, image_url="x/{path}", say=lambda *a: None).run({"book": None})
    assert not (old / "p0003").exists()
    assert json.loads((old / "p0003.parts.json").read_text())["t1"]["ref"] == "other/p3/t1"
    assert json.loads((old / "p0003.readings.json").read_text())["t1"] == {"r2": {"rows": []}}
    assert online.per_part_left(out / "site" / "public") == []
