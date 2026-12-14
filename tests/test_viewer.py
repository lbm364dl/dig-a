"""The viewer's JSON and image endpoints, on the small made-up book of test_diga (read only, no model)."""
import json
import threading
from pathlib import Path
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from diga import cli, viewer
from tests.test_diga import library, run  # noqa: F401  (the fixture)


def get(path, q=None):
    from urllib.parse import parse_qs, urlparse
    u = urlparse(path)
    return viewer.route(u.path, parse_qs(u.query))


def test_book_page_element_and_first_reading(library, tmp_path):
    better = tmp_path / "t7b.csv"       # a later reading that corrects 260 back to 200, adopted as the base
    better.write_text("region,maize,rice,cassava\nBantam,120,30,7\nBatavia,200,4?,8\nWest-Java,320,75,15\n", encoding="utf-8")
    assert run("import", "book/p1/t7", str(better), "--method", "typed again") == 0
    assert run("adopt", "book/p1/t7", "latest", "--reason", "second look") == 0
    assert run("flag", "book/p1/t7/r002/rice", "--reason", "digit unclear", "--why", "faint") == 0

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
    dist = {r["is_base"]: r["distance"] for r in el["readings"]}      # the History tab's bar: how far each reading is from the settled table
    assert dist[True]["cells"] == 0 and dist[False]["cells"] >= 1 and dist[False]["filled"] > 0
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
        assert b"dig-a viewer" in urllib.request.urlopen(base + "/").read()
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
    assert c["id"] == "c001" and c["value"] and c["doubt"] and c["open"] and "dig-a view book/p1/t7/r002/maize" in c["brief"]
    _, el = get("/api/element?slug=book&ref=book/p1/t7")
    assert "r002|maize" in el["doubts"]
    r = viewer.route_post("/api/comment", {"slug": "book", "page": 1, "box": [10, 10, 200, 90], "text": "a heading nobody holds"})[1]
    assert r["id"] == "c002" and "--box 10 10 200 90" in r["brief"]
    assert [x["id"] for x in get("/api/comments?slug=book&page=1")[1]["comments"]] == ["c001", "c002"]
    # R34: a real error needs its cause recorded before it is answered: a complaint filed with the comment's id
    assert run("comments", "book", "--answer", "c001", "--text", "misread 200 as 260", "--close", "--by", "agent") == 1
    assert run("complaints", "book", "--file", "u1", "--text", "comment c001: 200 read as 260, no check compares figures with OCR here",
               "--by", "agent (opus, step 13)") == 0
    assert run("comments", "book", "--answer", "c001", "--text", "misread 200 as 260", "--close", "--by", "agent (opus, step 13)") == 0
    c1 = next(x for x in viewer.comments("book") if x["id"] == "c001")
    assert not c1["open"] and c1["answers"][0]["text"] == "misread 200 as 260" and c1["answers"][0]["cause"] == {"complaint": ["c001"]}
    from diga import harness as H
    assert H.comment_counts("book")["caught"] == 1 and H.comment_cause("book", "c001") == {"complaint": ["c001"]}
    assert [x["id"] for x in viewer.comments("book", open_only=True)] == ["c002"]
    viewer.answer_comment("book", "c002", "the region below, not this one", "me", "edit")
    c2 = next(x for x in viewer.comments("book") if x["id"] == "c002")
    assert c2["text"] == "the region below, not this one" and c2["versions"] and not c2["answers"]
    viewer.answer_comment("book", "c002", None, "me", "delete")
    assert [x["id"] for x in viewer.comments("book")] == ["c001"]
    for bad in ({"slug": "book", "page": 1, "text": ""}, {"slug": "book", "page": 1, "ref": "book/p1/t7", "row": "r999", "text": "x"},
                {"slug": "book", "page": 1, "box": [5, 5, 1, 1], "text": "x"}):
        with pytest.raises(viewer.Bad):
            viewer.route_post("/api/comment", bad)


def test_one_comment_on_several_targets(library):
    """R32: one comment pointing at several cells, a line and a region; each cell gets a doubt; the brief names them all;
    the first target stays at the top level for readers that know only one."""
    ts = [{"ref": "book/p1/t7", "row": "r001", "col": "rice"}, {"ref": "book/p1/t7", "row": "r002", "col": "maize"},
          {"ref": "book/p1/t7", "row": "r002", "col": "maize"},                       # picked twice: one target
          {"ref": "book/p1/t7", "row": "r003"}, {"box": [10, 900, 300, 940], "label": "a printed note"}]
    c = viewer.route_post("/api/comment", {"slug": "book", "page": 1, "targets": ts, "text": "these do not add up", "by": "ana", "doubt": True})[1]
    assert len(c["targets"]) == 4 and c["ref"] == "book/p1/t7" and c["row"] == "r001" and c["col"] == "rice"
    assert [t.get("value") for t in c["targets"][:2]] == ["30", "260"] and c["targets"][3] == {"box": [10.0, 900.0, 300.0, 940.0], "label": "a printed note"}
    assert all(t.get("doubt") for t in c["targets"][:3]) and "doubt" not in c["targets"][3]
    _, el = get("/api/element?slug=book&ref=book/p1/t7")
    assert {"r001|rice", "r002|maize"} <= set(el["doubts"]) and "r003" in el["rowdoubts"]
    b = c["brief"]
    assert "On 4 things on pdf page 1:" in b and "book/p1/t7/r002/maize" in b and "cell holds '260'" in b and "box 10 900 300 940" in b
    item = next(x for x in viewer.review("comment")["items"] if x["id"] == c["id"])
    assert len(item["targets"]) == 4
    for bad in ([], [{"row": "r001"}], [{"ref": "book/p1/t7", "row": "r999"}]):
        with pytest.raises(viewer.Bad):
            viewer.route_post("/api/comment", {"slug": "book", "page": 1, "targets": bad, "text": "x"})


def _js_balanced(src: str) -> str | None:
    """A rough parse of a script without node: brackets must pair once strings, template literals (with ${} inside),
    comments and regex literals are skipped. Catches a `//` dropped in the middle of a line, which comments out its end."""
    pairs, stack, i, n = {")": "(", "]": "[", "}": "{"}, [], 0, len(src)
    prev = ""                                   # the last significant character, to tell a regex from a division
    while i < n:
        ch = src[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if src.startswith("//", i):
            i = src.find("\n", i) if "\n" in src[i:] else n
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            if j < 0:
                return f"unclosed comment at {i}"
            i = j + 2
            continue
        if ch in "'\"":
            j = i + 1
            while j < n and src[j] != ch:
                if src[j] == "\n":
                    return f"string broken by a line end at {i}"
                j += 2 if src[j] == "\\" else 1
            i, prev = j + 1, "a"
            continue
        if ch == "`":
            stack.append("`")
            i += 1
            while i < n and stack and stack[-1] == "`":
                c = src[i]
                if c == "\\":
                    i += 2
                elif c == "`":
                    stack.pop()
                    i += 1
                elif src.startswith("${", i):
                    stack.append("${")
                    i += 2
                else:
                    i += 1
            prev = "a"
            continue
        if ch == "/" and (prev == "" or prev in "(,=:[!&|?{};+-*%<>~^" or src[max(0, i - 7):i].rstrip().endswith("return")):
            j, cls = i + 1, False
            while j < n and (cls or src[j] != "/"):
                if src[j] == "\n":
                    return f"regex broken by a line end at {i}"
                if src[j] == "\\":
                    j += 1
                elif src[j] == "[":
                    cls = True
                elif src[j] == "]":
                    cls = False
                j += 1
            i, prev = j + 1, "a"
            continue
        if ch in "([{":
            stack.append(ch)
        elif ch in ")]}":
            if ch == "}" and stack and stack[-1] == "${":
                stack.pop()
                i += 1
                # back inside the template literal that held this ${...}
                while i < n and stack and stack[-1] == "`":
                    c = src[i]
                    if c == "\\":
                        i += 2
                    elif c == "`":
                        stack.pop()
                        i += 1
                    elif src.startswith("${", i):
                        stack.append("${")
                        i += 2
                    else:
                        i += 1
                prev = "a"
                continue
            if not stack or stack[-1] != pairs[ch]:
                line = src.count("\n", 0, i) + 1
                return f"unbalanced '{ch}' at script line {line}"
            stack.pop()
        prev = ch if ch in "([{,=:!&|?;+-*%<>~^}])" else "a"
        i += 1
    return f"unclosed {stack[-1]!r}" if stack else None


def test_viewer_script_parses(tmp_path):
    """The viewer's inline script parses (a stray `//` once broke all drawing): node --check when node is there, else a rough parse."""
    import re
    import shutil
    import subprocess
    scripts = re.findall(r"<script>(.*?)</script>", viewer.page_html(), re.S)
    assert scripts, "no inline script in the viewer's page"
    for p in viewer.page_parts():          # each part of the script stands on its own: a brace left open in one is found there
        if p.suffix == ".js":
            assert _js_balanced(p.read_text(encoding="utf-8")) is None, (p.name, _js_balanced(p.read_text(encoding="utf-8")))
    for k, js in enumerate(scripts):
        assert _js_balanced(js) is None, _js_balanced(js)
        node = shutil.which("node")
        if node:
            f = tmp_path / f"viewer{k}.js"
            f.write_text(js, encoding="utf-8")
            r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True, timeout=60)
            assert r.returncode == 0, r.stderr[-2000:]


def test_rough_parse_catches_a_comment_mid_line():
    assert _js_balanced("const a=f(1,{b:2});\nfunction g(){return `x${a}y`.replace(/[}]/g,'')}") is None
    assert _js_balanced("const a=f(1, // why\n{b:2});") is None
    assert _js_balanced("if(x){y()} // fine\nz(1);") is None
    assert _js_balanced("if(x){y() // a note } \nz(1);") is not None


def test_review_lists_everything_across_books(library):
    """/api/review: comments with their answers, open doubts with what was decided meanwhile, held digits with the value used,
    misprints kept with their note; each with a link to its cell; cached per book and refreshed when a log changes."""
    held = "region,maize,rice,cassava\nBantam,120,30,7\nBatavia,260,4?,8\nWest-Java,320,75,15\n"
    import pathlib, tempfile
    f = pathlib.Path(tempfile.mkdtemp()) / "t7b.csv"
    f.write_text(held, encoding="utf-8")
    assert run("import", "book/p1/t7", str(f), "--method", "typed again") == 0
    assert run("adopt", "book/p1/t7", "latest", "--reason", "second look") == 0
    assert run("flag", "book/p1/t7/r002/maize", "--reason", "looks like 200 on the scan", "--why", "look-alike") == 0
    assert run("decide", "book/p1/t7/r002/maize", "--decision", "use 200 until a person looks", "--use", "200", "--evidence", "glyph-trace") == 0
    assert run("confirm", "book/p1/t7/r003/maize", "--outcome", "misprint kept", "--note", "the parts give 302", "--seen", "320") == 1   # R45: what kind?
    assert run("confirm", "book/p1/t7/r003/maize", "--outcome", "misprint kept", "--note", "the parts give 302", "--seen", "320",
               "--why", "misprint", "--evidence", "column-sum") == 0
    viewer.route_post("/api/comment", {"slug": "book", "page": 1, "ref": "book/p1/t7", "row": "r001", "col": "rice", "text": "is this 30?", "by": "ana"})
    viewer.answer_comment("book", "c001", "yes, 30 is printed", "agent")

    _, r = get("/api/review")
    c = r["counts"]
    assert c["doubt"] >= 1 and c["held"] == 1 and c["misprint"] == 1 and c["comment"] == 1 and c["open_comments"] == 1
    assert r["books"][0]["slug"] == "book" and r["ms"] >= 0
    by = {it["kind"]: it for it in r["items"]}
    d = next(it for it in r["items"] if it["kind"] == "doubt" and it["col"] == "maize")
    assert d["href"] == "book/p1/t7/r002/maize" and d["label"] == "Batavia" and d["decision"].startswith("use 200") and d["use"] == "200"
    assert d["found_by"] and d["at"]
    assert d["check"] == "look" and d["why"] == ["look-alike"] and d["evidence"] == ["glyph-trace"]      # R45 codes, with their chips
    assert [(x["axis"], x["code"]) for x in d["chips"]] == [("check", "look"), ("why", "look-alike"), ("evidence", "glyph-trace")]
    assert d["chips"][1]["label"] == "Look-alike" and d["chips"][1]["icon"] and d["chips"][1]["group"] == "print" and d["chips"][1]["colour"]
    assert by["misprint"]["why"] == ["misprint"] and by["misprint"]["evidence"] == ["column-sum"]
    assert "chips" in by["held"]                                 # a held cell carries its doubt's codes (none here: no doubt on it)
    assert by["held"]["value"] == "4?" and by["held"]["col"] == "rice" and by["held"]["href"] == "book/p1/t7/r002/rice"
    assert by["misprint"]["value"] == "320" and "302" in by["misprint"]["text"] and by["misprint"]["seen"] == "320"
    cm = by["comment"]
    assert cm["status"] == "answered" and cm["answers"][0]["text"] == "yes, 30 is printed" and cm["href"] == "book/p1/t7/r001/rice"

    _, voc = get("/api/reasons")
    assert voc["why"]["faint"]["label"] == "Faint" and voc["evidence"]["row-identity"]["icon"] and voc["groups"]["print"]["colour"]
    assert voc["check"]["sum"]["why"] == "sum-off" and "match" not in voc["check"]["sum"]
    _, el = get("/api/element?slug=book&ref=book/p1/t7")
    dd = el["doubts"]["r002|maize"][0]
    assert dd["why"] == ["look-alike"] and dd["evidence"] == ["glyph-trace"] and el["suggestions"]["r002|maize"]["evidence"] == ["glyph-trace"]

    _, only = get("/api/review?kind=held")
    assert {it["kind"] for it in only["items"]} == {"held"} and only["counts"]["doubt"] == c["doubt"]
    with pytest.raises(viewer.Bad):
        get("/api/review?kind=nonsense")

    cached = viewer._REVIEW_BOOK["book"]
    assert viewer.book_review("book") is cached[1]               # nothing changed: the same list, not recomputed
    assert run("fix", "book/p1/t7/r002/rice", "--to", "40", "--seen", "40", "--reason", "sharper crop") == 0
    _, r2 = get("/api/review")
    assert r2["counts"]["held"] == 0                             # the log changed: that element is read again


def test_send_a_comment_to_an_agent(library, capsys):
    """'Send to agent': a send event in comments.jsonl; queued until an answer comes; sending again after an answer queues it again."""
    c = viewer.route_post("/api/comment", {"slug": "book", "page": 1, "ref": "book/p1/t7", "text": "why two Batavia lines?", "by": "ana", "send": True})[1]
    assert c["queued"] and c["sent"]
    viewer.route_post("/api/comment", {"slug": "book", "page": 1, "text": "not sent", "by": "ana"})
    assert [x["id"] for x in viewer.queued()] == ["c001"]
    lines = [json.loads(l) for l in (viewer._comments_file("book")).read_text(encoding="utf-8").splitlines()]
    assert {"event": "send", "id": "c001"}.items() <= lines[1].items() and lines[1]["by"] == "ana" and lines[1]["at"]
    capsys.readouterr()
    assert run("comments", "--queued") == 0
    out = capsys.readouterr().out
    assert "book c001" in out and "why two Batavia lines?" in out and "not sent" not in out
    assert run("comments", "--queued", "--json") == 0
    js = json.loads(capsys.readouterr().out)
    assert [(x["slug"], x["id"]) for x in js] == [("book", "c001")] and "dig-a comments book --answer c001" in js[0]["brief"]

    assert run("comments", "book", "--answer", "c001", "--text", "one is a subtotal", "--no-error", "as printed", "--by", "agent") == 0
    assert viewer.queued() == []
    _, r = get("/api/review?kind=comment")
    assert next(x for x in r["items"] if x["id"] == "c001")["status"] == "answered"
    viewer.answer_comment("book", "c001", None, "ana", "send")             # look again
    q = viewer.queued("book")
    assert [x["id"] for x in q] == ["c001"] and "look again" in q[0]["brief"] and "one is a subtotal" in q[0]["brief"]
    _, r = get("/api/review?kind=comment")
    assert next(x for x in r["items"] if x["id"] == "c001")["status"] == "sent"
    viewer.answer_comment("book", "c001", "settled", "agent", "close")
    assert viewer.queued() == []
    with pytest.raises(viewer.Bad):
        viewer.answer_comment("book", "c001", None, "ana", "send")         # closed: reopen first


def test_viewer_draws_a_span_down_rows_as_one_merged_cell(tmp_path):
    """structOf (viewer.html) keeps a span DOWN rows (a brace) and marks the cells it covers on the lines below, which the
    table then skips, so the anchor cell is drawn once with rowspan over its lines."""
    import json as _json
    import re as _re
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    html = viewer.page_html()
    src = html[html.index("function structOf("):html.index("const headText")]
    assert "rowspan=\"${rs.length}\"" in html and "ST.under[r.id]" in html
    el = {"columns": [{"id": "label"}, {"id": "a"}, {"id": "b"}], "rows": [{"id": "r001"}, {"id": "r002"}, {"id": "r003"}],
          "structure": {"spans": [{"row": "r001", "cols": ["b"], "anchor": "b", "rows": ["r001", "r002"]},
                                  {"row": "r003", "cols": ["a"], "anchor": "a"}]}}
    f = tmp_path / "s.js"
    f.write_text(src + f"\nconst ST=structOf({_json.dumps(el)});console.log(JSON.stringify({{spans:ST.spans,under:Object.fromEntries(Object.entries(ST.under).map(([k,v])=>[k,[...v]]))}}));", encoding="utf-8")
    out = _json.loads(subprocess.run([node, str(f)], capture_output=True, text=True, timeout=60).stdout)
    assert out["spans"]["r001"][0]["rows"] == ["r001", "r002"] and out["under"] == {"r002": ["b"]}
    assert "r003" not in out["spans"]          # one column, one line: not a span, drawn as a plain cell


def test_a_comment_with_no_error_and_the_unit_shows_open_comments(library, capsys):
    """R34: 'no error' is a cause too; R19: harness next and done show the open comments on a unit's pages."""
    from diga import harness as H
    viewer.route_post("/api/comment", {"slug": "book", "page": 1, "text": "why is this page empty?", "by": "tester"})
    assert H.unit_comments("book", {"pages": [1]})[0]["id"] == "c001" and H.unit_comments("book", {"pages": [2]}) == []
    assert run("comments", "book", "--answer", "c001", "--text", "Nothing is printed there.", "--no-error", "a question; the page is blank",
               "--by", "agent") == 0
    n = H.comment_counts("book")
    assert n["no_error"] == 1 and n["caught"] == 0
    with pytest.raises(lib_error()):
        viewer.answer_comment("book", "c001", "x", "bad<name>")


def lib_error():
    return viewer.Bad


def test_map_endpoint(library):
    """R38: a map trial's files beside a page come back as one JSON (polygons in scan pixels, evidence, doubts, legend,
    georeference with a model the viewer evaluates, checks, treaty probes drawn on the scan); read only."""
    from diga import lib
    d = lib.source_dir("book") / "maps" / "p001"
    d.mkdir(parents=True)
    W, H = 1000, 1400
    # an affine graticule: lon = 20 + 10 u, lat = 10 - 14 v (u = x/W, v = y/H)
    lin = {"lon": [20, 10, 0], "lat": [10, 0, -14], "scale": [W, H], "rms_km": 1.5, "p95_km": 3, "max_km": 4, "n": 40,
           "leave_line_out": [{"line": "lat 5", "rms_km": 2.0, "max_km": 3.0}], "leave_line_out_rms_km": 2.0}
    (d / "georef.json").write_text(json.dumps({"size": [W, H], "frame": [0, 0, W, H], "km_per_px": 1.1,
        "lines": [{"kind": "lat", "value": 5, "label": "5 left margin", "n": 3, "dropped": 0}],
        "samples": {"lat 5": [[0, 500], [500, 500], [1000, 500]]}, "models": {"poly1": lin}}), encoding="utf-8")
    ring = [[100, 100], [400, 100], [400, 500], [100, 500]]
    feat = {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[21, 9], [24, 9], [24, 5], [21, 5], [21, 9]]]},
            "properties": {"region": "pink#1", "kind": "polity", "name_printed": "BRITISH", "name_normalised": "Somewhere (British)",
                           "status": "British sphere", "class": "pink", "treaty_refs_printed": "12", "area_km2": 120000,
                           "_px": [ring], "_evidence": [["line", "tint", "fade", "label"]],
                           "doubts": [{"what": "the wash fades", "px_from": [400, 100], "px_to": [400, 500]}, {"what": "runs off the sheet"}]}}
    (d / "map.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [feat],
        "properties": {"title_printed": "A MAP", "map_date": "1894", "georef_model": "poly1", "legend_printed": "British Pink",
                       "source": {"slug": "book", "pdf_page": 1}}}), encoding="utf-8")
    (d / "tint_keys.json").write_text(json.dumps({"classes": {"pink": {"boxes": [[0, 0, 5, 5]], "from": "legend"}, "paper": {"boxes": []}}}), encoding="utf-8")
    (d / "treaty_probes.json").write_text(json.dumps([{"name": "west side on 21E", "region": "pink#1", "select": "lon<21.5",
                                                       "expect": {"lon": 21}, "text": "the 21st meridian"}]), encoding="utf-8")
    (d / "checks.json").write_text(json.dumps({"closure": [{"region": "pink#1", "closed": True, "valid_as_drawn": True}], "overlaps": [],
                                               "treaty": [{"name": "west side on 21E", "mean_km": 0.0, "rms_km": 0.0, "max_abs_km": 0.0, "vertices": 2}]}), encoding="utf-8")
    before = sorted(p.name for p in d.iterdir())
    _, b = get("/api/book?slug=book")
    assert b["maps"] == [1] and b["pages"][0]["map"]
    kind, m = get("/api/map?slug=book&page=1")
    assert kind == "json" and m["map"] and m["size"] == [W, H] and m["title"] == "A MAP"
    f = m["features"][0]
    assert f["status_class"] == "sphere" and f["rings"][0][0] == [100.0, 100.0] and f["evidence"][0] == ["line", "tint", "fade", "label"]
    assert f["evidence_share"]["line"] == 0.25 and 100 < f["anchor"][0] < 400 and 100 < f["anchor"][1] < 500
    placed = [x for x in m["doubts"] if x["placed"]]
    assert len(m["doubts"]) == 2 and placed[0]["px"] == [400.0, 300.0] and [x for x in m["doubts"] if not x["placed"]][0]["px"] == f["anchor"]
    assert m["georef"]["model"] == "poly1" and m["georef"]["lon"] == [20, 10, 0] and m["georef"]["tracks"][0]["px"][1] == [500, 500]
    assert m["legend"][0]["key"] == "pink" and m["legend"][0]["printed"] == "British Pink" and m["legend"][0]["features"] == ["pink#1"]
    p = m["probes"][0]
    assert len(p["vertices_px"]) == 2 and p["mean_km"] == 0.0
    assert all(abs(x - 100) < 0.5 for x, _ in p["line_px"])        # lon 21 is x = 100 on this graticule: the inverse holds
    assert sorted(p.name for p in d.iterdir()) == before          # read only
    with pytest.raises(viewer.Bad):
        get("/mapimg?slug=book&page=1&name=../map.geojson")
    with pytest.raises(viewer.Bad):
        get("/api/map?slug=book&page=9")


def test_costs_endpoint(library):
    """R39: the cost panel's data: per-unit rows from costs.jsonl and the book's totals, with the weekly share's range."""
    from diga import lib
    kind, empty = get("/api/costs?slug=book")
    assert kind == "json" and empty["units"] == [] and empty["done"] == 0 and empty["per_page_usd"] is None
    row = lambda u, st, usd, pct: {"book": "book", "unit": u, "pages": [1, 2], "status": st,
        "attempts": [{"run": "r", "by": "agent", "claimed": "2026-11-12T10:00:00+01:00", "ended": "2026-11-12T10:10:00+01:00", "end": st, "usd": usd}],
        "wall_s": 600, "tokens": {"input": 10, "cache_write_5m": 100, "cache_write_1h": 0, "cache_read": 1000, "output": 50},
        "models": {"claude-sonnet-5-5": 3}, "tool_calls": 4, "usd": usd, "overhead_usd": {"startup": 1.0}, "total_usd": usd + 1.0,
        "subscription_pct": {"pct": pct, "lo": pct * .9, "hi": pct * 1.1, "points": 4, "borrowed": False},
        "vlm": {"calls": 2, "input_tokens": 5, "output_tokens": 5}, "local_sec": {"ocr_gpu": 3.0}, "prices": "2026-11-12"}
    (lib.source_dir("book") / "costs.jsonl").write_text("\n".join(json.dumps(r) for r in [row("u1", "done", 2.0, 0.5), row("u2", "released", 1.0, 0.2)]) + "\n", encoding="utf-8")
    _, c = get("/api/costs?slug=book")
    assert c["done"] == 1 and len(c["units"]) == 2 and c["usd"] == 3.0 and c["pages_done"] == 2 and c["per_page_usd"] == 1.5
    assert c["week"]["pct"] == 0.5 and abs(c["week"]["lo"] - 0.45) < 1e-9 and c["overhead_usd"] == 1.0


def test_settle_from_the_viewer(library):
    """R48: a reviewer settles a figure from the print: as printed (checked), or a fix to what the print reads."""
    from diga.element import Element
    from diga import lib
    el = Element(lib.Ref.parse("book/p1/t7"))
    now = el.state()["rows"]["r001"]["maize"]
    _, r = viewer.route_post("/api/settle", {"slug": "book", "ref": "book/p1/t7", "row": "r001", "col": "maize",
                                             "action": "as_printed", "value": now, "by": "reviewer"})
    assert r["ok"] and r["settled"]
    st = el.state()
    assert not el.open_issues("r001", "maize")
    assert viewer._checked(el, st)["r001|maize"]["how"] == "as printed"
    _, r = viewer.route_post("/api/settle", {"slug": "book", "ref": "book/p1/t7", "row": "r001", "col": "maize",
                                             "action": "fix", "value": "121", "by": "reviewer"})
    assert r["ok"] and el.state()["rows"]["r001"]["maize"] == "121"
    with pytest.raises(viewer.Bad):       # the table changed meanwhile: refused
        viewer.route_post("/api/settle", {"slug": "book", "ref": "book/p1/t7", "row": "r001", "col": "maize",
                                          "action": "as_printed", "value": now, "by": "reviewer"})


def test_line_place_points_the_table_at_an_unheld_line():
    """Where the table holds a printed line no cell holds (the viewer's focus on the right). From the page where it was seen:
    Crockett 1896 pdf p200, Table I, the P.P. column: the pinned box of r005's P.P. cell covers '17.6' only, so '17.2 16.8' printed
    beside it was a pink line, and the viewer pointed at nothing in the table."""
    rows = {"r004": {"n": "103", "pp": "3 13.2 12.9 12.6"}, "r005": {"n": "104", "pp": "4 17.6 17.2 16.8"}, "r006": {"n": "105", "pp": "5 22.0 21.5 21.0"}}
    cells = [{"row": "r005", "col": "pp", "box": [809.3, 124.6, 846.7, 137.2]}, {"row": "r005", "col": "n", "box": [100, 124, 130, 137]},
             {"row": "r006", "col": "pp", "box": [809, 140, 846, 152]}]
    # the cell of the row it follows prints the line's figures: that cell
    p = viewer.line_place(rows, "r005", "17.2 16.8", [856.1, 125.4, 937.5, 135.5], cells)
    assert p == {"rows": ["r005"], "between": ["r005", "r006"], "cells": ["r005|pp"], "how": "text"}
    # no cell prints it: the cells of the rows beside it, straight above or below it on the scan
    p = viewer.line_place(rows, "r005", "99.9", [805, 138, 850, 139], cells)
    assert p["how"] == "position" and p["cells"] == ["r005|pp", "r006|pp"] and p["rows"] == ["r005", "r006"]
    # nothing corresponds: only where it sits; above the first row: the first row
    p = viewer.line_place(rows, None, "77", [400, 10, 420, 12], cells)
    assert p == {"rows": ["r004"], "between": ["r004"], "cells": [], "how": None}
    # one figure that is part of another figure is not a match
    assert viewer.line_place(rows, "r004", "3.2", None, cells)["how"] is None


def test_an_element_printed_in_pieces_is_drawn_where_each_piece_is():
    """字源 pdf 1106 e2 (bǐ): its start at the bottom of the left column, its paragraph at the top of the right one. One hull would cover the
    page between them; each piece is its own region. A headword beside its line, and lines and diagrams one under the other, stay one."""
    from diga import viewer
    left = [[95, 756, 119, 782], [130, 770, 460, 795], [105, 900, 455, 943]]          # headword, its line, the sources below
    right = [[525, 69, 950, 212]]                                                      # the paragraph, top of the right column
    assert viewer.regions(left + right) == [[95, 756, 460, 943], [525, 69, 950, 212]]
    one_column = [[104, 366, 117, 378], [131, 374, 474, 408], [71, 552, 504, 744]]     # 威: headword, line, paragraph under its diagram
    assert len(viewer.regions(one_column)) == 1


def test_attention_lists_what_waits_on_a_page(library):
    """The page's "Needs attention" list (/api/attention): every open doubt with who raised it, why (in words, from the reason codes) and
    what is kept meanwhile; held digits; misprints kept (for information); open comments with their state; the page's coverage along; a
    thing dealt with leaves the list and counts as done. Box faults come apart (part=placement)."""
    held = "region,maize,rice,cassava\nBantam,120,30,7\nBatavia,260,4?,8\nWest-Java,320,75,15\n"
    import pathlib, tempfile
    f = pathlib.Path(tempfile.mkdtemp()) / "t7b.csv"
    f.write_text(held, encoding="utf-8")
    assert run("import", "book/p1/t7", str(f), "--method", "typed again") == 0
    assert run("adopt", "book/p1/t7", "latest", "--reason", "second look") == 0
    assert run("flag", "book/p1/t7/r002/maize", "--reason", "looks like 200 on the scan", "--why", "look-alike") == 0
    assert run("decide", "book/p1/t7/r002/maize", "--decision", "use 200 until a person looks", "--use", "200", "--evidence", "glyph-trace") == 0
    assert run("confirm", "book/p1/t7/r003/maize", "--outcome", "misprint kept", "--note", "the parts give 302", "--seen", "320",
               "--why", "misprint", "--evidence", "column-sum") == 0
    viewer.route_post("/api/comment", {"slug": "book", "page": 1, "ref": "book/p1/t7", "row": "r001", "col": "rice", "text": "is this 30?", "by": "ana"})

    _, a = get("/api/attention?slug=book&page=1")
    assert a["page"] == 1 and set(a["counts"]) == set(viewer.ATT_KINDS) and "coverage" in a and a["ms"] >= 0
    by = {}
    for e in a["entries"]:
        by.setdefault(e["kind"], []).append(e)
    d = next(e for e in by["doubt"] if e["row"] == "r002" and e["col"] == "maize")
    assert d["label"] == "Batavia" and d["who"] == "an agent" and d["what"] == "looks like 200 on the scan"
    assert d["nature"] == "a look-alike character" and d["why"] == ["Look-alike"]
    assert d["use"] == "200" and d["held_now"] == "260" and not d["kept"] and d["decision"].startswith("use 200")
    assert d["key"].startswith("doubt|book/p1/t7|") and d["ref"] == "book/p1/t7"
    # R115: adopting the typed table does not close in bulk the doubts of the cells it changed: r002/rice ('45' read, '4?' typed)
    # stays an open doubt until evidence covers it, and is listed as one, not as a held digit
    assert not by.get("held") and any(e["row"] == "r002" and e["col"] == "rice" for e in by["doubt"])
    assert by["misprint"][0]["value"] == "320"
    cm = by["comment"][0]
    assert cm["what"] == "is this 30?" and cm["label"] == "Bantam" and cm["state"] in ("saved", "waiting") and cm["state_text"]
    assert a["total"] == sum(a["counts"][k] for k in ("doubt", "figure", "held", "line", "comment"))
    assert a["counts"]["misprint"] == 0 and by["misprint"][0]["waits_on"] != "person"          # for information: counts hold what waits on a person (R153)
    n_doubt, done = sum(1 for e in a["entries"] if e["kind"] == "doubt"), a["done"]["doubt"]
    assert d["waits_on"] == "person" and d["group"] == "unproved" and d["working"] == "200"       # an agent's working value: to confirm (R153)
    assert a["confirm"]["doubt"] >= 1 and a["counts"]["doubt"] + a["confirm"]["doubt"] == sum(1 for e in a["entries"] if e["kind"] == "doubt" and e["waits_on"] == "person")

    # dealt with in the viewer: the doubt leaves the list and counts as done; the comment closed, the same
    _, r = viewer.route_post("/api/settle", {"slug": "book", "ref": "book/p1/t7", "row": "r002", "col": "maize",
                                             "action": "as_printed", "value": "260", "by": "reviewer"})
    assert r["ok"]
    viewer.answer_comment("book", cm["id"], "yes", "ana", "close")
    _, a2 = get("/api/attention?slug=book&page=1")
    assert sum(1 for e in a2["entries"] if e["kind"] == "doubt") == n_doubt - 1 and a2["done"]["doubt"] == done + 1
    assert a2["counts"]["comment"] == 0 and a2["done"]["comment"] == 1
    assert not any(e["key"] == d["key"] for e in a2["entries"])

    _, p = get("/api/attention?slug=book&page=1&part=placement")
    assert "entries" in p and all(e["kind"] == "placement" and e["what"] for e in p["entries"])


def test_attention_says_a_doubts_kind_in_words():
    """A misprint kept with its decision is told apart from an unreadable digit and from a sum that does not close."""
    assert viewer._nature({"why": ["sum-off", "misprint"]}) == "a misprint in the book; a sum that does not close"
    assert viewer._nature({"why": ["smudge"]}) == "hard to read on the scan (smudge)"
    assert viewer._nature({"why": []}) is None
    assert viewer._decision({"reason": "x is smudged", "decision": "x is smudged; use 5.940"}) == "use 5.940"
    assert viewer._decision({"reason": "same", "decision": "same"}) is None
    assert viewer._calm("652. — PARAPLUIES ET PARASOLS : EN COTON") == "652. — Parapluies et parasols : en coton"


def test_a_choice_for_a_figure_leaves_its_line_doubt_and_the_to_check_list(library):
    """Seen on mappas-brasil-1841-42 pdf 28: taking the suggested value for 14.081$26? also 'decided' the doubt on the whole line
    (i005, a shape check) with that value, and the figure stayed among the things to check. A choice for a figure answers the
    figure's doubts only; once a person made it, the figure no longer waits for a person."""
    from diga.element import Element
    from diga import lib
    el = Element(lib.Ref.parse("book/p1/t7"))
    line = el.issue("r002", None, "4 cells filled where the lines around have 2", "check", found_by="check:shape")
    cell = el.issue("r002", "maize", "a digit is hidden", "agent")
    el.decide(cell["id"], "the sum closes with 55", "agent", use="55")
    _, r = viewer.route_post("/api/settle", {"slug": "book", "ref": "book/p1/t7", "row": "r002", "col": "maize",
                                             "action": "use", "value": "55", "by": "reviewer"})
    st = el.state()
    assert r["decided"] == [cell["id"]]
    assert not st["issues"][line["id"]].get("decision")
    assert viewer._taken_by_person(st, st["issues"][cell["id"]]) and not viewer._taken_by_person(st, st["issues"][line["id"]])
    keys = [e["key"] for e in viewer.attention("book", 1, with_comments=False)["entries"]]
    assert f"doubt|book/p1/t7|{line['id']}" in keys and f"doubt|book/p1/t7|{cell['id']}" not in keys




def test_settled_by_evidence_is_checked_and_is_no_question_for_a_person(library):
    """R82, Mappas 1841-42 pdf 28: a digit under a blot that the block's sum leaves one value for. The claim is checked; the value must
    fit what the cell shows; a claim that does not close is refused; the cell leaves what waits for a person and is listed as
    restored; when a cell of the claim changes, it comes back."""
    import pytest
    from diga.element import Element
    from diga import lib, settles
    el = Element(lib.Ref.parse("book/p1/t7"))
    st = el.state()
    col = "maize"
    parts = [r for r in st["rows"] if str(st["rows"][r].get(col) or "").strip().isdigit() and len(str(st["rows"][r][col]).strip()) >= 2][:3]
    assert len(parts) == 3
    a, b, total = parts
    want = str(st["rows"][a][col]).strip()
    el.correct(total, col, str(int(want) + int(st["rows"][b][col])), "agent", "test: make it the total of the two", seen="as set")
    el.correct(a, col, want[:-1] + "?", "agent", "test: the last digit is under a blot", seen=want[:-1] + "?")
    st = el.state()
    claim = f"sum:{total}/{col}={a}/{col}+{b}/{col}"
    ok = settles.check(el, st, a, col, want, claim)
    assert ok["kind"] == "sum" and len(ok["parts"]) == 2
    other = want[:-1] + ("1" if want[-1] != "1" else "2")
    with pytest.raises(lib.DigaError):
        settles.check(el, st, a, col, other, claim)                        # fits the print, does not close
    with pytest.raises(lib.DigaError):
        settles.check(el, st, a, col, "9" + want, claim)                   # does not fit what the cell shows
    with pytest.raises(lib.DigaError):
        settles.check(el, st, a, col, want, f"sum:{total}/{col}={a}/{col}+{b}/{col}+{b}/{col}")      # a cell twice
    with pytest.raises(lib.DigaError):
        settles.check(el, st, a, col, want, f"same:{a}/{col}")
    assert settles.fits_print("?815$277", "1.815$277") and not settles.fits_print("?815$277", "815$277")
    assert settles.fits_print("Estados do R?? da Prata", "Estados do Rio da Prata") and not settles.fits_print("Estados do R?? da Prata", "Hespanha")
    iss = [i for i in el.open_issues(a, col) if i.get("col") == col] or [el.issue(a, col, "a digit is under a blot", "agent")]
    el.decide(iss[0]["id"], "the sum leaves one value", "agent", use=want, settles=[ok])
    att = viewer.attention("book", 1, with_comments=False)
    assert f"doubt|book/p1/t7|{iss[0]['id']}" in [e["key"] for e in att["restored"]]
    assert not [e for e in att["entries"] if e.get("row") == a and e.get("col") == col]
    el.correct(b, col, str(int(st["rows"][b][col]) + 1), "agent", "test: a part of the claim changes", seen="as set")
    viewer._ATT_EL.clear()
    att = viewer.attention("book", 1, with_comments=False)
    assert not att["restored"] and [e for e in att["entries"] if e.get("row") == a and e.get("col") == col]


def test_a_note_on_the_print_is_part_of_the_record_and_found_from_each_cell(library):
    """R83, Mappas 1841-42 pdf 28: a block total 1.000$000 more than its lines while the page total agrees with the lines. One note,
    written in the viewer, on the total, naming the other cells; it is listed for the page and can be taken back."""
    from diga.element import Element
    from diga import lib
    el = Element(lib.Ref.parse("book/p1/t7"))
    rows = list(el.state()["rows"])
    a, b = rows[0], rows[1]
    _, r = viewer.route_post("/api/note", {"slug": "book", "ref": "book/p1/t7", "row": a, "col": "maize", "by": "reviewer",
                                           "text": "the total is more than its lines", "cells": [f"{b}/maize"]})
    assert r["ok"]
    notes = [e for e in viewer.attention("book", 1, with_comments=False)["entries"] if e["kind"] == "pnote"]
    assert len(notes) == 1 and notes[0]["row"] == a and notes[0]["by"] == "reviewer"
    assert [(c["row"], c["col"]) for c in notes[0]["cells"]] == [(b, "maize")]
    assert [n for n in el.state()["notes"] if n.get("about") == "print"]
    viewer.route_post("/api/note", {"slug": "book", "ref": "book/p1/t7", "withdraw": r["n"], "by": "reviewer"})
    viewer._ATT_EL.clear()
    assert not [e for e in viewer.attention("book", 1, with_comments=False)["entries"] if e["kind"] == "pnote"]


def _pin_by_hand(el, cells):
    """A pin sidecar written for the test: the element's cells with what the OCR read (no page words needed)."""
    from diga import lib, pin
    st = el.state()
    side = {"version": st["version"], "fp": pin.fingerprint(st), "code": pin.PIN_CODE, "noise": pin.NOISE_CODE, "pitch": 20.0, "counts": {"share": 1.0},
            "cells": [{"row": r, "col": c, "status": s, "how": "token", "box": [100 + 60 * i, 200, 140 + 60 * i, 212], "token": t}
                      for i, (r, c, s, t) in enumerate(cells)]}
    lib.write_json(pin.sidecar_path(el), side)


def test_a_figure_the_rule_skips_is_for_information_not_waiting(library):
    """A figure the OCR reads otherwise in a sum that holds with the settled value is not worth a look by dig-a's own rule
    (refresh.ocr_worth): the page's list keeps it for information with the rule's reason. R124: a figure the OCR alone reads otherwise
    is never a person's question by itself either: it is kept for information too, marked as waiting for an agent's first look, and
    nothing of it is "To check". The R41 count (ocr_disagree) is the same as before."""
    from diga.element import Element
    from diga import lib, refresh
    el = Element(lib.Ref.parse("book/p1/t7"))
    st = el.state()
    held = refresh.holding_cells(st, False, None)
    assert ("r002", "rice") in held and ("r002", "maize") not in held          # 30+45 = 75 holds; 120+260 is not 320
    _pin_by_hand(el, [("r002", "rice", "near", "48"), ("r002", "maize", "near", "200"), ("r003", "maize", "differs", "999")])
    viewer._ATT_EL.clear()
    att = viewer.attention("book", 1, with_comments=False)
    assert not [e for e in att["entries"] if e["kind"] == "figure"] and att["counts"]["figure"] == 0
    info = {(e["row"], e["col"]): e for e in att["for_information"]}
    assert set(info) == {("r002", "rice"), ("r002", "maize"), ("r003", "maize")}
    assert info[("r002", "rice")]["skip"] == "the sums hold with the settled value" and info[("r002", "rice")]["ocr"] == "48"
    assert not info[("r002", "rice")].get("for_agent")
    # skipped for agents ('a word of another figure') but on no evidence that 320 is printed: an agent's first look, not a person's
    assert info[("r003", "maize")]["for_agent"] and info[("r003", "maize")]["first"] == "figure"
    assert info[("r002", "maize")]["for_agent"]
    assert not [e for e in att["entries"] if e["kind"] in ("figure", "doubt", "held")]
    assert viewer.ocr_disagree(el, el.state())["open"] == 3                    # the R41 bar counts them all, as before


def test_confirm_on_a_cell_with_no_doubt_records_the_check(library, capsys):
    """c010 (Mappas): a figure the OCR reads otherwise, checked against the print and found as printed, with no doubt open: confirm
    records the check (no doubt is raised to be settled) and the viewer counts the cell as checked; a new value undoes it."""
    from diga.element import Element
    from diga import lib
    el = Element(lib.Ref.parse("book/p1/t7"))
    _pin_by_hand(el, [("r002", "rice", "near", "48")])
    assert viewer.ocr_disagree(el, el.state())["open"] == 1
    assert run("confirm", "book/p1/t7/r002/rice", "--seen", "45: the 5 is closed at the top", "--outcome", "as printed") != 0       # not without saying the cell has no doubt
    assert run("confirm", "book/p1/t7/r002/rice", "--seen", "45: the 5 is closed at the top", "--outcome", "as printed", "--no-doubt") == 0
    assert "checked" in capsys.readouterr().out
    st = el.state()
    assert not [i for i in st["issues"].values() if i.get("row") == "r002" and i.get("col") == "rice"]        # no doubt made up
    chk = viewer._checked(el, st)
    assert chk["r002|rice"]["how"] == "as printed" and chk["r002|rice"]["seen"].startswith("45")
    assert viewer.ocr_disagree(el, st) == {"open": 0, "checked": 1, "outdated": False}
    assert run("confirm", "book/p1/t7/r002/rice", "--seen", "45", "--outcome", "not an error") != 0       # only 'as printed' without a doubt
    el.correct("r002", "rice", "46", "test", "test: another value", seen=None)
    assert "r002|rice" not in viewer._checked(el, el.state())       # the check was of 45


def test_the_page_is_its_parts_each_listed_once():
    """The viewer's page is kept in parts (viewer_page/); parts.txt names every one of them once, in the order they are joined."""
    parts = viewer.page_parts()
    on_disk = {p for p in viewer.PAGE.rglob("*") if p.is_file() and p.suffix in (".html", ".css", ".js")}
    assert set(parts) == on_disk and len(parts) == len(set(parts))
    html = viewer.page_html()
    assert html.lstrip().lower().startswith("<!doctype html") and html.count("<style>") == 1 and html.rstrip().endswith("</html>")


def test_named_values_are_the_figures_a_note_names_that_fit_the_cell():
    """R90: figures an agent names in a doubt's words become readings to choose from, when they fit what the cell shows."""
    from diga import numfmt
    fmt = numfmt.declared({"numbers": {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}})
    note = "last two digits not decided at 1400 dpi; 4.042$375 x 7% = 282$966 is a candidate, 282$900 is as read"
    assert viewer._named_values("282$9??", [note], fmt) == ["282$966", "282$900"]          # not 4.042$375: it does not fit the cell
    assert viewer._named_values("12.038", ["the total closes with 12.638, not 12.038"], fmt) == ["12.638"]
    assert viewer._named_values("Bahia", ["see 12.638"], fmt) == []


def test_a_value_entered_against_a_printed_rate_is_said(library, tmp_path):
    """A correction in the viewer that a rate printed in the table speaks against says so in its answer (Mappas pdf 72 r063)."""
    from diga import checks, cli, lib
    from diga.element import Element
    f = tmp_path / "d.csv"
    f.write_text("good,value,rate,duty\nA,1000,7 por %,70\nB,2000,»,140\nC,3000,»,210\nD,6016,»,421\n", encoding="utf-8")
    assert cli.main(["import", "book/p1/d", str(f), "--method", "typed"]) == 0
    assert checks.rate_of("1½ por %") == 0.015 and checks.rate_of("Arrobas") is None
    got = viewer.settle_cell("book", {"ref": "book/p1/d", "row": "r004", "col": "duty", "action": "fix", "value": "481", "by": "reviewer"})
    a = got["against"][0]
    assert a["rate"] == "7" and a["expected"] == 421 and a["off"] == 60 and a["holds"] == 3
    got = viewer.settle_cell("book", {"ref": "book/p1/d", "row": "r004", "col": "duty", "action": "fix", "value": "421", "by": "reviewer"})
    assert "against" not in got


def test_check_raises_a_line_that_a_printed_rate_speaks_against(library, tmp_path, capsys):
    from diga import cli, lib
    from diga.element import Element
    f = tmp_path / "d.csv"
    f.write_text("good,value,rate,duty\nA,1000,7 por %,70\nB,2000,»,140\nC,3000,»,210\nD,6016,»,481\nE,5000,2 por %,100\nF,,17 »,850\nG,4000,17 »,2?0\n", encoding="utf-8")
    assert cli.main(["import", "book/p1/d", str(f), "--method", "typed"]) == 0
    capsys.readouterr()
    cli.main(["check", "book/p1/d"])
    out = capsys.readouterr().out
    assert "column duty = value x the rate in rate: holds in 3/4" in out and "7 % of 6016 is 421" in out
    assert "not read at book/p1/d/r007/duty ('2?0'): 17 % of 4000 is 680" in out          # the rate read through the repeat mark
    el = Element(lib.Ref.parse("book/p1/d"))
    got = [i for i in el.open_issues() if i["found_by"] == "check:rate"]
    assert [(i["row"], i["col"]) for i in got] == [("r004", "duty")]                       # E, one value with several rates, is not raised
