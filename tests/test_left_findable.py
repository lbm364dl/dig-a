"""What is left is findable and clearable by agents, in every book (tool run 20261119T030158-tool-851d):
(a) a sum doubt raised by a reader or a book's script is tried by explain-sums and cleared by a decision;
(b) `dig-a issues` filters: where (pN, pN-M, pN/PART, --page), --decided, --why, --use-printed;
(c) hand-in and the refresh list name the doubts an agent's own decision settles (a slip read as printed; a sum said to close, no claim);
(d) no list is cut without the count and the command that prints every one;
(e) several cells in one contact sheet."""
from diga import harness as H, lib, pin, refresh as R
from diga.element import Element

from test_folio import library, run  # noqa: F401  (the fixture)
from test_progress import HARNESS, clock  # noqa: F401  (the fixture)


def _accept(tmp_path):
    H.path("book").write_text(HARNESS, encoding="utf-8")
    assert run("harness", "next", "book") == 0
    rep = tmp_path / "rep.txt"
    rep.write_text("did it\nharness: nothing", encoding="utf-8")
    assert run("harness", "done", "book", "u1", "--report", str(rep)) == 0


def _list():
    _, st, _ = H.state("book")
    return R.checklist("book", st["u1"]["unit"])


def _items(kind):
    return [it for it in _list()["items"] if it["kind"] == kind]


def _t7():
    return Element(lib.Ref.parse("book/p1/t7"))


# ---- (a) ------------------------------------------------------------------------------------------------------------------------

def test_a_script_or_reader_sum_doubt_clears_after_explain_sums_and_a_decision(library, tmp_path, clock):
    _accept(tmp_path)
    el = _t7()
    by_script = el.issue("r001", "maize", "the lines do not add up (book script)", "a script", found_by="check_book sum", why=["sum-off"])
    by_reader = el.issue("r001", "rice", "this figure breaks the column's sum", "an agent", found_by="reader", why=["sum-off"])
    said = " ".join(it["what"] for it in _items("sums"))
    assert f"{by_script['id']} r001/maize: dig-a never tried" in said
    assert f"{by_reader['id']} r001/rice: dig-a never tried" in said           # a reader's sum doubt is listed too (it was not before)
    assert "dig-a explain-sums book --write" in _items("sums")[0]["fix"]
    assert run("explain-sums", "book", "--write") == 0
    st = el.state()
    for i in (by_script, by_reader):           # no sum on the page has this figure as its total: recorded as such ('norel')
        assert st["issues"][i["id"]]["detail"]["norel"]
    assert "never tried" not in " ".join(it["what"] for it in _items("sums"))
    for i in (by_script, by_reader):
        el.decide(i["id"], "looked at the print: legible as typed; the lines it adds are on the page before", "agent")
    assert not _items("sums")                  # answered: nothing left on the list


# ---- (b) ------------------------------------------------------------------------------------------------------------------------

def test_issues_filters_by_where_decision_why_and_printed_value(library, capsys):
    el = _t7()
    slip = el.issue("r001", "maize", "printed 120, the lines say 110", "agent", why=["sum-off", "misprint"], evidence=["close-look"])
    el.decide(slip["id"], "a misprint kept as printed", "agent", use="120")
    other = el.issue("r002", "maize", "260 or 200", "agent", why=["look-alike"], evidence=["close-look"])
    el.decide(other["id"], "the 6 may be a 0", "agent", use="200")
    el.issue("r003", "rice", "faint", "agent", why=["faint"])                # open, not decided
    t8 = library / "t8.csv"
    t8.write_text("region,maize\nBantam,120\n", encoding="utf-8")
    assert run("import", "book/p1/t8", str(t8), "--method", "typed by hand") == 0
    Element(lib.Ref.parse("book/p1/t8")).issue("r001", "maize", "odd", "agent", why=["misprint"])

    capsys.readouterr()
    assert run("issues", "book", "p1/t8") == 0
    out = capsys.readouterr().out
    assert "book/p1/t8/r001/maize" in out and "book/p1/t7" not in out and "1 open issues" in out
    assert run("issues", "book", "p1/t7", "--decided") == 0
    out = capsys.readouterr().out
    assert "1 open issues" not in out and f"{slip['id']}  book/p1/t7/r001/maize" in out and "r003/rice" not in out and "2 open issues" in out
    assert run("issues", "book", "p1-1/t7", "--decided", "--why", "misprint,rounding", "--use-printed") == 0
    out = capsys.readouterr().out
    assert "book/p1/t7/r001/maize" in out and "r002/maize" not in out and "1 open issues" in out
    assert run("issues", "book/p1/t7", "--why", "faint") == 0 and "r003/rice" in capsys.readouterr().out
    assert run("issues", "book", "--page", "1", "--why", "misprint") == 0
    out = capsys.readouterr().out
    assert "book/p1/t7/r001/maize" in out and "book/p1/t8/r001/maize" in out and "2 open issues" in out
    assert run("issues", "book", "--page", "2") == 0 and "0 open issues" in capsys.readouterr().out


# ---- (c) ------------------------------------------------------------------------------------------------------------------------

def test_hand_in_and_refresh_list_name_slips_and_sums_said_to_close(library, tmp_path, clock, capsys):
    el = _t7()
    slip = el.issue("r001", "maize", "the column does not add", "agent", why=["sum-off", "misprint"], evidence=["close-look"])
    el.decide(slip["id"], "120 is printed clearly: a misprint kept", "agent", use="120")
    claim = el.issue("r002", "maize", "260 or 200", "agent", why=["look-alike"], evidence=["column-sum"])
    el.decide(claim["id"], "With 200 the maize column adds to its printed total 320; with 260 it does not.", "agent", use="200")
    neg = el.issue("r003", "rice", "faint", "agent", why=["faint"], evidence=["close-look"])
    el.decide(neg["id"], "no choice closes the column; kept as read", "agent", use="75")
    capsys.readouterr()
    _accept(tmp_path)                                              # listed, never refused
    out = capsys.readouterr().out
    assert "u1 accepted" in out
    assert (f"[slip] book/p1/t7/r001/maize {slip['id']}" in out
            and f"dig-a confirm book/p1/t7 --issue {slip['id']} --outcome \"misprint kept\" --why sum-off,misprint" in out)
    assert (f"[sum-claim] book/p1/t7/r002/maize {claim['id']}" in out
            and f"dig-a decide book/p1/t7/r002/maize --issue {claim['id']} --decision \"…\" --use 200 --settled-by sum:" in out)
    assert "r003/rice" not in out                                  # 'no choice closes' is no claim of a sum
    left = _items("left")
    assert len(left) == 1 and set(left[0]["cells"]) == {slip["id"], claim["id"]}
    assert len(R.every_line(left[0])) == 2 and all("dig-a " in x for x in R.every_line(left[0]))
    assert run("harness", "refresh-list", "book", "u1") == 0
    assert f"--issue {claim['id']} --decision" in capsys.readouterr().out     # each with its command
    # settled as printed: the slip goes; restored with a claim: the other
    assert run("confirm", "book/p1/t7", "--issue", slip["id"], "--outcome", "misprint kept", "--why", "sum-off,misprint",
               "--evidence", "close-look", "--seen", "120", "--note", "printed so") == 0
    assert {x for x in _items("left")[0]["cells"]} == {claim["id"]}
    assert R.speaks_of_sum("the CG rows close with 545") and not R.speaks_of_sum("does not add to its total")


def test_a_held_cell_whose_suggestion_says_a_sum_closes_is_listed(library, tmp_path, clock):
    el = _t7()
    iss = el.issue("r002", "maize", "middle digit 1 or 4", "agent", why=["damaged"], evidence=["column-sum"])
    el.decide(iss["id"], "With 200 the maize column adds to its printed total; with 290 it does not.", "agent", use="200")
    assert run("fix", "book/p1/t7/r002/maize", "--to", "2?0", "--expect", "260", "--seen", "2?0: middle digit blurred",
               "--reason", "the record holds what is legible") == 0
    got = R.left_items(el, el.state())
    assert [(x["kind"], x["cell"]) for x in got] == [("sum-claim", "r002/maize")]
    assert "--use 200 --settled-by sum:" in got[0]["command"]


# ---- (d) ------------------------------------------------------------------------------------------------------------------------

def test_no_list_is_cut_without_the_count_and_the_command_that_prints_all(library, tmp_path, clock, capsys):
    _accept(tmp_path)
    t = library / "t9.csv"
    t.write_text("region,a\n" + "".join(f"place {k},{k}\n" for k in range(12)), encoding="utf-8")
    assert run("import", "book/p1/t9", str(t), "--method", "typed by hand") == 0
    t9 = Element(lib.Ref.parse("book/p1/t9"))
    ids = [t9.issue(f"r{k:03d}", "a", "odd", "agent", found_by="reader")["id"] for k in range(1, 12)]     # 11 doubts with no code
    it = next(i for i in _items("reasons") if i["where"] == "book/p1/t9")
    assert "… and 3 more" in it["what"] and "dig-a harness refresh-list book u1 --all" in it["what"]
    assert len(R.every_line(it)) == 11
    capsys.readouterr()
    assert run("harness", "refresh-list", "book", "u1") == 0
    out = capsys.readouterr().out
    assert "… and 3 more" in out and f"- {ids[-1]} (doubt" not in out          # the count and the command, not every line
    assert run("harness", "refresh-list", "book", "u1", "--all") == 0
    out = capsys.readouterr().out
    assert all(f"- {i} (doubt, r" in out for i in ids)                     # every one, with --all
    # an entry's own text clipped in the line (a sum doubt's long explanation) is kept whole too
    iss = Element(lib.Ref.parse("book/p1/t7")).issue("r003", "maize", "does not add", "dig-a", found_by="check:sum", why=["sum-off"])
    Element(lib.Ref.parse("book/p1/t7")).explain(iss["id"], {"v": 1, "tried": [{"step": "digit", "label": "x", "found": 0}],
                                                             "explain": None, "candidates": [], "said": "nothing fits " + "y" * 300}, "dig-a")
    it = next(i for i in _items("sums") if i["where"] == "book/p1/t7")
    assert "y…)" in it["what"] and "refresh-list book u1 --all" in it["what"] and R.every_line(it)[0].endswith("y" * 50 + ")")
    assert all(f"{i} (doubt" in R.brief("book", _list()).split("every one (11): ")[1] for i in ids)    # the brief names them all


# ---- (e) ------------------------------------------------------------------------------------------------------------------------

def test_a_contact_sheet_of_three_cells(library, capsys):
    from PIL import Image
    el = _t7()
    st = el.state()
    side = {"version": st["version"], "fp": pin.fingerprint(st), "code": pin.PIN_CODE, "noise": pin.NOISE_CODE, "at": lib.now(),
            "cells": [{"row": f"r00{k}", "col": "maize", "status": "traced", "how": "token", "token": tok,
                       "box": [150, 120 + 25 * k, 200, 135 + 25 * k]} for k, tok in ((1, "120"), (2, "200"), (3, "320"))]}
    lib.write_json(pin.sidecar_path(el), {**side, "counts": pin.counts(side)})
    capsys.readouterr()
    assert run("view", "book/p1/t7/r001/maize", "r002/maize", "p1/t7/r003/maize") == 0
    out = capsys.readouterr().out.splitlines()
    img = Image.open(out[0].strip())
    assert img.width > 100 and img.height > 100
    assert "3 cells" in out[1]
    assert "1. book/p1/t7/r001/maize  stored '120'  OCR '120'" in out[2]
    assert "2. book/p1/t7/r002/maize  stored '260'  OCR '200'" in out[3]     # the stored value and the OCR's word side by side
    assert "3. book/p1/t7/r003/maize  stored '320'  OCR '320'" in out[4]
    f = library / "cells.txt"
    f.write_text("book/p1/t7/r001/maize\n# a comment\nr002/maize\n", encoding="utf-8")
    assert run("view", "--list", str(f)) == 0 and "2 cells" in capsys.readouterr().out
    assert run("view", "book/p1/t7/r002/maize") == 0                       # one cell: the view as before
    assert "stored" not in capsys.readouterr().out
