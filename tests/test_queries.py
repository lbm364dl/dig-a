"""R55: questions to the library. Coverage notes (parse, backfill on the marks, the refresh item), the gazetteer (refs checked, lookup by
name and date, the area check), `dig-a ask` (evidence pack, stored answers citing the print, gaps filed as complaints, staleness), the
viewer's answers and coverage, and library/geo never published."""
import json

import pytest

from diga import ask, covnotes, gazetteer, geo, lib, online, refresh as R, viewer
from diga.element import Element

from test_folio import library, run  # noqa: F401  (the fixture)


def _book(tmp_path):
    """A crop table and an area table with footnotes as IIA prints them, and an end note."""
    t = tmp_path / "crops.txt"
    t.write_text("Allemagne 1) | 3.443 | 2.697\nAutriche | 160 | 150\nErythrée | 9 | 4[6)]\nNiger 5) | 1 | (6)\n", encoding="utf-8")
    assert run("import", "book/p1/crops", str(t), "--lines", "--columns", "label,1935,1936", "--method", "typed") == 0
    f = tmp_path / "fn.txt"
    f.write_text("1) | Y compris la Sarre; dans la moyenne on a adopté une évaluation pour ce territoire.\n"
                 "5) | Voir notes à la fin du volume. — 6) Y compris le Tigrai.\n", encoding="utf-8")
    assert run("import", "book/p1/footnotes", str(f), "--lines", "--columns", "key,text", "--method", "typed") == 0
    a = tmp_path / "area.txt"
    a.write_text("2 | ALLEMAGNE * | _ | 470.715\n4 | AUTRICHE 2) * | _ | 83.868\n13 | FRANCE | 4) | 550.986\n", encoding="utf-8")
    assert run("import", "book/p2/area", str(a), "--lines", "--columns", "n,pays,key,area", "--method", "typed") == 0
    g = tmp_path / "fn2.txt"
    g.write_text("* | Frontières de 1937.\n2) | Depuis le 13 mars 1938, l'Autriche fait partie de l'Allemagne.\n"
                 "4) | Superficie mesurée par le service géographique de l'armée, y compris la laisse de la mer.\n", encoding="utf-8")
    assert run("import", "book/p2/footnotes", str(g), "--lines", "--columns", "key,text", "--method", "typed") == 0
    n = tmp_path / "note.txt"
    n.write_text("ALLEMAGNE (Y COMPRIS L'AUTRICHE)\nLes territoires des Sudètes figurent encore dans la Tchécoslovaquie.\n", encoding="utf-8")
    assert run("import", "book/p3/text", str(n), "--kind", "text", "--method", "typed") == 0


def _geo(tmp_path):
    d = lib.home() / "geo" / "cshapes-2.0"
    d.mkdir(parents=True)
    feat = lambda code, name, area, y0, y1: {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
                                             "properties": {"cntry_name": name, "area": area, "gwcode": code, "gwsyear": y0, "gwsmonth": 2,
                                                            "gwsday": 10, "gweyear": y1, "gwemonth": 9, "gweday": 29, "capname": "x"}}
    (d / "cshapes2.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [
        feat(255, "Germany (Prussia)", 470833, 1920, 1938), feat(255, "Germany (Prussia)", 496652, 1938, 1945)]}), encoding="utf-8")


def test_parse_reads_inclusions_frontiers_and_dates():
    p = covnotes.parse("1) Y compris la Sarre; dans la moyenne on a adopté une évaluation.")
    assert p["includes"] == ["la Sarre"] and not p["excludes"]
    assert covnotes.parse("10) Non compris la Birmanie.")["excludes"] == ["la Birmanie"]
    assert covnotes.parse("9) Non compris la partie européenne de l'U. R. S. S.")["excludes"] == ["la partie européenne de l'U. R. S. S"]
    assert covnotes.parse("* Frontières de 1937.")["frontiers"] == "1937"
    assert covnotes.parse("Germany (1937 area)")["frontiers"] == "1937"
    p = covnotes.parse("Excluding Northern Ireland; including the Channel Islands.")
    assert p["includes"] == ["the Channel Islands"] and p["excludes"] == ["Northern Ireland"]
    assert covnotes.parse("Depuis le 13 mars 1938, l'Autriche fait partie de l'Allemagne.")["from"] == "1938-03-13"
    assert covnotes.parse("A partir de 1933 la Haute-Volta a été partagée")["from"] == "1933"
    assert not covnotes.says_anything(covnotes.parse("Superficie récoltée."))
    assert covnotes.about(covnotes.parse("Y compris la Sarre.")) == "area"
    assert covnotes.about(covnotes.parse("Y compris les mandarines.")) == "content"


def test_backfill_proposes_notes_on_the_marked_cells(library, tmp_path, capsys):
    _book(tmp_path)
    assert run("coverage-note", "book", "--backfill", "--dry-run") == 0
    assert not covnotes.notes("book")                                            # a dry run writes nothing
    assert run("coverage-note", "book", "--backfill") == 0
    ns = {(n["source"]["page"], n["source"]["mark"]): n for n in covnotes.notes("book").values()}
    sarre = ns[(1, "1")]
    assert sarre["includes"] == ["la Sarre"] and sarre["status"] == "proposed" and sarre["src"] == covnotes.SRC
    assert [(a["ref"], a["row"]) for a in sarre["applies_to"]] == [("book/p1/crops", "r001")]
    tig = ns[(1, "6")]                                     # split out of a run-on footnote line
    assert tig["includes"] == ["le Tigrai"]
    assert [(a["row"], a.get("year")) for a in tig["applies_to"]] == [("r003", "1936")]   # '(6)' among Niger's figures is a figure
    front = ns[(2, "*")]
    assert front["frontiers"] == "1937" and {a["row"] for a in front["applies_to"]} == {"r001", "r002"}
    assert [a["row"] for a in ns[(2, "4")]["applies_to"]] == ["r003"]          # the key column '4)'
    # the footnote that speaks of a territory in other words is left to an agent: the refresh item
    un = covnotes.unstructured("book", [2])
    assert [n["mark"] for n in un] == ["2"]
    assert "coverage" in R.KINDS and R.ITEM_SINCE["coverage"] == 4          # checklist 4 added coverage (R55)
    # a second run proposes nothing new; confirm and reject are recorded
    assert run("coverage-note", "book", "--backfill") == 0
    assert len(covnotes.notes("book")) == len(ns)
    assert run("coverage-note", "book", "--confirm", sarre["id"], "--how", "seen on the page") == 0
    assert covnotes.notes("book")[sarre["id"]]["status"] == "confirmed"
    # an agent adds the unstructured one by hand, citing its line; it then leaves the refresh list
    assert run("coverage-note", "book/p2/footnotes/r002", "--add", "--says", "Austria part of Germany from 1938-03-13, kept apart",
               "--from", "1938-03-13", "--applies-to", "book/p2/area/r002", "--seen", "Depuis le 13 mars 1938 …") == 0
    assert covnotes.unstructured("book", [2]) == []
    assert [c["id"] for c in covnotes.applying("book", "book/p2/area", "r002")]


def test_gazetteer_checks_refs_and_looks_up_by_date(library, tmp_path, capsys):
    _book(tmp_path)
    _geo(tmp_path)
    e = {"id": "germany-frontiers-1937", "name": "Germany, frontiers of 1937", "kind": "state", "valid": {"from": "1935-03-01", "to": "1938-03-12"},
         "printed": [{"book": "book", "name": "Allemagne", "lang": "fr", "refs": ["book/p2/area/r001", "book/p1/crops/r001"], "years": "1928-1938"}],
         "area": [{"km2": 470715, "ref": "book/p2/area/r001/area"}], "polygon": {"dataset": "cshapes-2.0", "features": ["255@1920-02-10"]}}
    with pytest.raises(lib.FolioError, match="no row r099"):
        gazetteer.put({**e, "printed": [{"book": "book", "name": "Allemagne", "refs": ["book/p2/area/r099"]}]}, "t")
    with pytest.raises(lib.FolioError, match="no feature"):
        gazetteer.put({**e, "polygon": {"dataset": "cshapes-2.0", "features": ["255@1999-01-01"]}}, "t")
    f = tmp_path / "g.json"
    f.write_text(json.dumps(e), encoding="utf-8")
    assert run("gazetteer", "--put", str(f)) == 0
    ac = gazetteer.area_check(gazetteer.entries()["germany-frontiers-1937"])
    assert ac["polygon_km2"] == 470833 and ac["diff_pct"] == 0.03 and ac["verdict"] == "same territory"
    assert [x["id"] for x in gazetteer.lookup("Allemagne 1)", "1936")] == ["germany-frontiers-1937"]
    assert gazetteer.lookup("ALLEMAGNE *", "1938")                       # the book keeps the unit for 1938 (printed years)
    assert not gazetteer.lookup("Allemagne", "1946")
    assert not gazetteer.lookup("Allemagne", None, "otherbook")
    assert geo.at(255, "1939")["area_km2"] == 496652 and geo.number("470.715") == 470715 and geo.number("4,227,510", ".") == 4227510


def test_ask_gathers_evidence_and_stores_a_cited_answer(library, tmp_path, capsys):
    _book(tmp_path)
    _geo(tmp_path)
    assert run("coverage-note", "book", "--backfill") == 0
    f = tmp_path / "g.json"
    f.write_text(json.dumps({"id": "germany-frontiers-1937", "name": "Germany, frontiers of 1937", "kind": "state",
                             "valid": {"from": "1935-03-01", "to": "1938-03-12"},
                             "printed": [{"book": "book", "name": "Allemagne", "refs": ["book/p1/crops/r001"], "years": "1928-1938"}],
                             "area": [{"km2": 470715, "ref": "book/p2/area/r001/area"}],
                             "polygon": {"dataset": "cshapes-2.0", "features": ["255@1920-02-10"]}}), encoding="utf-8")
    assert run("gazetteer", "--put", str(f)) == 0
    ev = ask.evidence("which area?", ["book/p1/crops/r001"])
    r = ev["records"][0]
    assert r["name_printed"] == "Allemagne" and r["footnotes"][0]["mark"] == "1" and "Sarre" in r["footnotes"][0]["text"]
    assert r["coverage"] and "la Sarre" in r["coverage"][0]["says"]
    kinds = [h["kind"] for h in ev["same_book"]]
    assert kinds[0] == "text" and "book/p2/area/r001" in {h["ref"] for h in ev["same_book"]}      # definitions first
    assert "Sudètes" in ev["same_book"][0]["context"]
    assert [g["id"] for g in ev["gazetteer"]] == ["germany-frontiers-1937"] and ev["gazetteer"][0]["area_check"]["diff_pct"] == 0.03
    assert run("ask", "which area?", "--ref", "book/p1/crops/r001") == 0 and "Sarre" in capsys.readouterr().out
    # an answer: claims must cite; bad cites are refused
    data = {"question": "Which area does 'Allemagne 1)' stand for?", "records": ["book/p1/crops/r001"],
            "summary": "Germany in its 1937 frontiers, with the Saar.",
            "claims": [{"text": "Includes the Saar.", "cites": ["fn:book/p1/footnotes/r001"], "confidence": "high"},
                       {"text": "Table 1: frontiers of 1937, 470.715 km2.", "cites": ["book/p2/area/r001/area", "fn:book/p2/footnotes/r001"]},
                       {"text": "End note.", "cites": ["book/p3/text/r001", "book/p9"]},
                       {"text": "CShapes Germany 1920-1938.", "outside": [{"title": "CShapes 2.0", "feature": "cshapes-2.0:255@1920-02-10"}]}],
            "gazetteer": ["germany-frontiers-1937"], "polygon": {"gazetteer": "germany-frontiers-1937"},
            "open": ["the Saar before 1935"], "gaps": [{"text": "other years not extracted", "scope": "book"}]}
    with pytest.raises(lib.FolioError, match="cites nothing"):
        ask.store({**data, "claims": [{"text": "no source"}]}, "t")
    with pytest.raises(lib.FolioError, match="no such cell|no row|cannot cite"):
        ask.store({**data, "claims": [{"text": "x", "cites": ["book/p2/area/r099/area"]}]}, "t")
    a = ask.store(data, "t")
    assert a["polygon"]["area_check"]["diff_pct"] == 0.03 and a["claims"][0]["cites"][0]["kind"] == "footnote"
    assert a["claims"][2]["cites"][1] == {"kind": "page", "ref": "book/p9", "page": 9, "text": "page 9 (pdf)"}
    assert {d.get("ref") for d in a["depends_on"]} >= {"book/p1/crops", "book/p1/footnotes", "book/p2/area", "book/p3/text"}
    assert (ask.root() / f"{a['id']}.md").read_text(encoding="utf-8").startswith("# Which area")
    from diga import harness as H
    cs = H.complaints("book")
    gap = cs[a["gaps"][0]["complaint"]]
    assert gap["units"] == [f"ask:{a['id']}"] and "other years not extracted" in gap["text"]
    # the same gap from another answer is the same complaint, seen again
    b = ask.store({**data, "question": "Which area does Autriche stand for?", "records": ["book/p1/crops/r002"]}, "t")
    assert b["gaps"][0]["complaint"] == gap["id"] and len(H.complaints("book")[gap["id"]]["units"]) == 2
    # viewer: the answer is on the element of the record and of what it cites; coverage notes on the rows
    v = viewer.element_view("book/p1/crops")
    assert {x["id"] for x in v["answers"]} == {a["id"], b["id"]} and "r001" in next(x for x in v["answers"] if x["id"] == a["id"])["rows"]
    assert v["coverage"]["r001|label"][0]["includes"] == ["la Sarre"]
    v2 = viewer.element_view("book/p2/area")
    assert next(x for x in v2["answers"] if x["id"] == a["id"])["cells"] == ["r001|area"]
    kind, body = viewer.route("/api/answer", {"id": [a["id"]]})
    assert kind == "json" and body["claims"][0]["cites"][0]["label"].startswith("footnote (1)") and body["stale"] is False
    assert viewer.route("/api/answers", {})[1]["answers"]
    # stale when a cited element changes; --stale lists it; storing again is a new version
    assert not ask.stale(ask.answers()[a["id"]])
    assert run("fix", "book/p1/crops/r001/1935", "--to", "3.444", "--expect", "3.443", "--seen", "3.444", "--reason", "test") == 0
    st = ask.stale(ask.answers()[a["id"]])
    assert st and "book/p1/crops" in st[0]
    capsys.readouterr()
    assert run("ask", "--stale") == 0 and a["id"] in capsys.readouterr().out
    a2 = ask.store({**data, "changed": "area re-read"}, "t")
    assert a2["n"] == 2 and not ask.stale(ask.answers()[a["id"]]) and len(ask.versions(a["id"])) == 2


def test_geo_is_never_published(library, tmp_path):
    _geo(tmp_path)
    with pytest.raises(lib.FolioError, match="library/geo"):
        online.Publisher(lib.home() / "geo" / "site", say=lambda *a: None)
    out = tmp_path / "out"
    assert run("publish", str(out), "--image-url", "x/{path}") == 0
    files = [p for p in out.rglob("*") if p.is_file()]
    assert files and not any("cshapes" in p.name or "geo" in p.parts for p in files)
    assert not any('"coordinates"' in p.read_text(errors="ignore", encoding="utf-8") for p in files if p.suffix == ".json")
