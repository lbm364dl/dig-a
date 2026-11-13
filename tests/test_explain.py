"""R50: a failing sum is explained (or said to be unexplained) before it reaches a person; nothing is changed by it."""
from folio import checks, explain, lib
from folio.element import Element
from test_folio import library, run  # noqa: F401  (the fixture)


def table(cols, rows, notes=()):
    """A bare element state: first column the label, rows {id: [label, figures...]}."""
    return {"columns": [{"id": c} for c in cols], "rows": {r: dict(zip(cols, v)) for r, v in rows.items()},
            "roles": {}, "header": [], "spans": {}, "notes": [{"text": t, "n": i} for i, t in enumerate(notes)]}


def attempts(st, side=None):
    rels = checks.table_sums(st, True)
    return [(b, explain.attempt(st, r, b, rels, True, side)) for r in rels for b in r["bad"]]


def test_value_candidates_look_alike_dropped_and_swapped():
    assert [c["value"] for c in explain.value_candidates("8 731", 3731, True)] == ["3 731"]
    assert explain.value_candidates("8 731", 3731, True)[0]["kind"] == "digit"
    assert [c["value"] for c in explain.value_candidates("827", 27, True)] == ["27"]          # a digit too many
    assert [c["value"] for c in explain.value_candidates("1 254", 12354, True)] == ["12 354"]  # a digit dropped, regrouped
    assert [c["value"] for c in explain.value_candidates("1 245", 1425, True)] == ["1 425"]    # two digits the other way round
    assert explain.value_candidates("312 645", 177645, True) == []                            # two digits off: nothing
    assert explain.value_candidates("7?6", 736, True) == [] and explain.value_candidates("—", 3, True) == []


def test_a_look_alike_in_a_line_is_the_one_explanation():
    # Indisch p134 Table 62 (c008): 4 242 + 8 731 against a printed 7 973; the print has 3 731
    st = table(["label", "pupils", "rent", "material"], {"r1": ["a. Neutraal", "341", "165", "4 242"], "r2": ["b. Op godsdienstigen", "612", "3 040", "8 731"],
                                                         "r3": ["Totaal 1939", "953", "3 205", "7 973"]})
    [(b, a)] = attempts(st)
    assert (b["row"], b["col"]) == ("r3", "material")
    e = a["explain"]
    assert (e["kind"], e["row"], e["col"], e["value"], e["from"]) == ("digit", "r2", "material", "3 731", "8 731")
    assert "8 and 3 look alike" in e["why"] and "misprint" in e["why"]                      # the print decides, both ways said
    assert [t["step"] for t in a["tried"]] == [s for s, _ in explain.STEPS] and a["tried"][0]["found"] == 1
    assert st["rows"]["r2"]["material"] == "8 731"                                           # nothing changed


def test_nothing_explains_and_says_so_with_what_was_tried():
    st = table(["label", "m", "vf", "tot"], {"r1": ["A", "100", "50", "150"], "r2": ["B", "20", "30", "50"],
                                             "r3": ["Noord-Nieuw Guinee", "92 647", "84 998", "312 645"], "r4": ["C", "7", "8", "15"]})
    [(b, a)] = attempts(st)
    assert a["explain"] is None and not [c for c in a["candidates"] if c["kind"] != "notes"]
    assert "nothing explains a difference of 135 000" in a["said"] and "one digit misread" in a["said"]


def test_a_note_naming_the_figure_is_shown():
    st = table(["label", "m", "vf", "tot"], {"r1": ["A", "100", "50", "150"], "r2": ["B", "20", "30", "50"],
                                             "r3": ["N", "92 647", "84 998", "312 645"], "r4": ["C", "7", "8", "15"]},
               notes=["Tot. (1) includes persons of unknown sex: printed 312 645 exceeds M + V.-F. by 135 000"])
    [(b, a)] = attempts(st)
    assert a["explain"] is None and a["said"].startswith("a note on this table says: Tot. (1)")


def test_a_candidate_that_breaks_another_sum_is_dropped():
    # the b total prints 17 for 3 + 4 + 5 = 12. Reading the first line's 3 as 8 would close it but break that line's own
    # sum across (10 + 3 = 13), which holds: dropped. The total's 17 as 12 (7/2) also closes the sum across the total line.
    st = table(["label", "a", "b", "tot"], {"r1": ["x", "10", "3", "13"], "r2": ["y", "20", "4", "24"], "r3": ["z", "30", "5", "35"],
                                            "r4": ["Total", "60", "17", "72"]})
    b, a = next((b, a) for b, a in attempts(st) if b["col"] == "b")
    assert not any(c["row"] == "r1" and c["col"] == "b" for c in a["candidates"])
    e = a["explain"]
    assert (e["row"], e["col"], e["value"]) == ("r4", "b", "12") and any("also closes" in x for x in e["support"])


def test_a_gap_carried_from_the_lines_a_total_adds():
    # two lines each over M + V.F. (a footnoted Tot. that includes the unknown sex); the total line carries their sum
    rows = {f"r{i}": [f"L{i}", str(100 + i * 7), str(90 + i * 5), str(190 + i * 12)] for i in range(1, 9)}
    rows["r3"][3] = str(int(rows["r3"][3]) + 350)
    rows["r6"][3] = str(int(rows["r6"][3]) + 135000)
    rows["r9"] = ["Res."] + [str(sum(int(rows[f"r{i}"][k]) for i in range(1, 9))) for k in (1, 2, 3)]
    out = {b["row"]: a for b, a in attempts(table(["label", "m", "vf", "tot"], rows))}
    assert out["r9"]["explain"]["kind"] == "carried" and set(out["r9"]["explain"]["lines"]) == {"r3", "r6"}
    assert out["r6"]["explain"] is None and "nothing explains a difference of 135 000" in out["r6"]["said"]


def test_a_line_the_total_leaves_out():
    st = table(["label", "qty", "brut", "val"], {"r1": ["Pays étrangers", "5", "7", "9 718"], "r2": ["Colonies", "6", "8", "114"],
                                                 "r3": ["Total", "11", "15", "9 718"]})
    [(b, a)] = attempts(st)
    assert a["explain"]["kind"] == "lines" and a["explain"]["row"] == "r2" and a["explain"]["value"] is None


def test_ocr_reading_the_candidate_picks_it_among_several():
    st = table(["label", "a", "b", "v"], {"r1": ["a", "5", "7", "38"], "r2": ["b", "6", "8", "58"], "r3": ["Total", "11", "15", "91"]})
    [(b, a)] = attempts(st)                      # 38 as 33 or 58 as 53: nothing tells them apart
    assert a["explain"] is None and {c["value"] for c in a["candidates"]} == {"33", "53"} and "2 ways" in a["said"]
    [(b, a2)] = attempts(st, {("r2", "v"): {"token": "53", "crop": {"dpi": 500, "paddle": "53"}}})
    assert a2["explain"]["value"] == "53" and "the OCR reads 53 there" in a2["explain"]["why"]
    [(b, a3)] = attempts(st, {("r2", "v"): {"token": "58"}, ("r1", "v"): {"token": "38"}})
    assert a3["explain"] is None                 # the OCR agreeing with what is stored decides nothing


def test_check_records_the_attempt_and_changes_nothing(library, capsys):
    el = Element(lib.Ref.parse("book/p1/t7"))
    assert run("check", "book/p1/t7") == 0
    assert "tried: 'Batavia', maize as 200, not 260" in capsys.readouterr().out
    i = el.open_issues()[0]
    d = i["detail"]
    assert d["explain"]["row"] == "r002" and d["explain"]["value"] == "200" and d["explain"]["from"] == "260"
    assert d["members"] and d["tried"] and d["said"]
    assert el.state()["rows"]["r002"]["maize"] == "260"                     # a suggestion only: the value stands
    assert not el.state()["suggestions"]                                     # and not a decision the harness would count
    n = len(el.events())
    assert run("check", "book/p1/t7") == 0 and len(el.events()) == n         # the same attempt is not written again
    assert run("explain-sums", "book", "--write") == 0 and len(el.events()) == n
    assert "1 open sum doubts: 1 with one explanation" in capsys.readouterr().out


def test_explain_sums_backfills_an_old_doubt(library, capsys):
    el = Element(lib.Ref.parse("book/p1/t7"))
    el.issue("r003", "maize", "states 320, but the sum of r001..r002 is 380", "old check", found_by="check:sum",
             detail={"members": ["r001", "r002"], "axis": "rows", "printed": 320, "sum": 380})
    assert run("explain-sums", "book") == 0 and "tried" not in (el.open_issues()[0].get("detail") or {})   # a dry run writes nothing
    assert run("explain-sums", "book", "--write") == 0
    d = el.open_issues()[0]["detail"]
    assert d["explain"]["value"] == "200" and d["members"] == ["r001", "r002"]                            # joined to the old detail
    from folio import viewer
    item = next(x for x in viewer.element_review(el) if x.get("id") == el.open_issues()[0]["id"])
    assert item["explain"]["value"] == "200" and item["tried"] and item["explain_said"] and item["candidates"]
