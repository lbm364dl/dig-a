"""The viewer's JSON and image endpoints, on the small made-up book of test_folio (read only, no model)."""
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from folio import cli, viewer
from tests.test_folio import library, run  # noqa: F401  (the fixture)


def get(path, q=None):
    from urllib.parse import parse_qs, urlparse
    u = urlparse(path)
    return viewer.route(u.path, parse_qs(u.query))


def test_book_page_element_and_first_reading(library, tmp_path):
    better = tmp_path / "t7b.csv"       # a later reading that corrects 260 back to 200, adopted as the base
    better.write_text("region,maize,rice,cassava\nBantam,120,30,7\nBatavia,200,4?,8\nWest-Java,320,75,15\n")
    assert run("import", "book/p1/t7", str(better), "--method", "typed again") == 0
    assert run("adopt", "book/p1/t7", "latest", "--reason", "second look") == 0
    assert run("flag", "book/p1/t7/r002/rice", "--reason", "digit unclear") == 0

    kind, books = get("/api/books")
    assert kind == "json" and books["books"][0]["slug"] == "book"
    _, b = get("/api/book?slug=book")
    assert b["pages_read"] == 1 and b["totals"]["held"] == 1 and b["totals"]["open"] >= 1
    assert b["pages"][0]["n"] == 1 and b["pdf_pages"] == 1
    _, pg = get("/api/page?slug=book&page=1")
    assert pg["elements"][0]["ref"] == "book/p1/t7" and pg["width_pt"] > 0
    _, el = get("/api/element?slug=book&ref=book/p1/t7")
    assert [c["name"] for c in el["columns"]] == ["region", "maize", "rice", "cassava"]
    assert "r002|rice" in el["held"] and "r002|rice" in el["doubts"]
    assert el["first"]["reader"] == "import"
    assert [(d["row"], d["col"], d["first"] if "first" in d else d["other"]) for d in el["first"]["diffs"]] == [("r002", "maize", "260")] or \
        {d["col"] for d in el["first"]["diffs"]} >= {"maize"}
    _, rows = get("/api/rows?slug=book&ref=book/p1/t7")
    assert "rows" in rows                      # placed, or says why not: never an error
    _, cov = get("/api/coverage?slug=book&page=1")
    assert cov["available"] and "unheld" in cov


def test_images_and_refusals(library):
    kind, data = get("/img?slug=book&page=1&w=600")
    assert kind == "jpeg" and data[:2] == b"\xff\xd8"
    kind, crop = get("/img?slug=book&page=1&box=0,0,500,500&dpi=200")
    assert crop[:2] == b"\xff\xd8"
    for bad in ("/img?slug=book&page=9", "/img?slug=book&page=1&box=5,5,1,1", "/api/page?slug=nope&page=1", "/api/element?slug=book&ref=other/p1/x",
                "/api/element?slug=book&ref=book/p1/missing"):
        with pytest.raises(viewer.Bad):
            get(bad)


def test_served_over_http(library):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), viewer.handler())
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        assert b"folio viewer" in urllib.request.urlopen(base + "/").read()
        assert json.load(urllib.request.urlopen(base + "/api/books"))["books"][0]["slug"] == "book"
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/api/page?slug=book&page=7")
        assert e.value.code == 404
    finally:
        srv.shutdown()


def test_comments_from_the_viewer(library):
    """A person's comment on a cell: stored beside the book, optionally raised as a doubt, answered from the CLI."""
    c = viewer.route_post("/api/comment", {"slug": "book", "page": 1, "ref": "book/p1/t7", "row": "r002", "col": "maize",
                                           "text": "this 260 looks wrong: why?", "by": "tester", "doubt": True})[1]
    assert c["id"] == "c001" and c["value"] and c["doubt"] and c["open"] and "folio view book/p1/t7/r002/maize" in c["brief"]
    _, el = get("/api/element?slug=book&ref=book/p1/t7")
    assert "r002|maize" in el["doubts"]
    r = viewer.route_post("/api/comment", {"slug": "book", "page": 1, "box": [10, 10, 200, 90], "text": "a heading nobody holds"})[1]
    assert r["id"] == "c002" and "--box 10 10 200 90" in r["brief"]
    assert [x["id"] for x in get("/api/comments?slug=book&page=1")[1]["comments"]] == ["c001", "c002"]
    assert run("comments", "book", "--answer", "c001", "--text", "misread 200 as 260", "--close", "--by", "agent") == 0
    c1 = next(x for x in viewer.comments("book") if x["id"] == "c001")
    assert not c1["open"] and c1["answers"][0]["text"] == "misread 200 as 260"
    assert [x["id"] for x in viewer.comments("book", open_only=True)] == ["c002"]
    for bad in ({"slug": "book", "page": 1, "text": ""}, {"slug": "book", "page": 1, "ref": "book/p1/t7", "row": "r999", "text": "x"},
                {"slug": "book", "page": 1, "box": [5, 5, 1, 1], "text": "x"}):
        with pytest.raises(viewer.Bad):
            viewer.route_post("/api/comment", bad)
