"""A book's own check that does not fit a place the print shows right (misfits.py): the unit claims it, the check sets it aside, the
unit is accepted with the check pending, and the book's step answers the claim on the print; dig-a's own checks never read a claim.

Regression cases: the five units of tdc-fr-1867-1876-p1 refused only by check_tdc.py (waves 20261129T125 and 20261130T014): their
refusals' FAIL places, and what the check as it was then says with a claim on each (replayed on the record, run folder
library/runs/_project/20261130T045509-project-d7c7/replay.txt)."""
import json
import sys

import pytest

from diga import cli, harness as H, lib, misfits as MF, refresh, runner

from tests.test_runner import READY, as_agent, book  # noqa: F401

# the refusals as hand-in recorded them, and the places the check (taught to read claims) set aside with a claim on each
REFUSED = {
    "imp-200-203": (["  FAIL  p201/table/r031/moy_1867_1876 printed mean - (held for r027..r031, taken over r032):",
                     "  FAIL  p203/table/r029/moy_1867_1876 printed mean - (held for r027..r030, taken over r031):"],
                    ["p201/table/r031/moy_1867_1876", "p203/table/r029/moy_1867_1876"]),
    "imp-216-219": (["  FAIL  p219/table/r013/moy_1867_1876 printed mean - (held for r011..r013, taken over r014):",
                     "  FAIL  p219/table/r025/moy_1867_1876 printed mean - (held for r024..r025, taken over r026):"],
                    ["p217/table/r027/moy_1867_1876", "p219/table/r003/moy_1867_1876", "p219/table/r013/moy_1867_1876",
                     "p219/table/r025/moy_1867_1876"]),
    "imp-192-195": (["  FAIL  p195/table/r018 TOTAUX Quantités mean 77,351 printed nowhere in its block, and nothi",
                     "  FAIL  p195/table/r030 TOTAUX Quantités mean 146,212 printed nowhere in its block, and noth"],
                    ["p194/table/r016", "p194/table/r026", "p195/table/r018", "p195/table/r030"]),
    "imp-134-137": (["  FAIL  p136/table/r012/moy_1867_1876 printed mean 9,044,831; nothing recorded on the block ",
                     "  FAIL  p136/table/r013 TOTAUX Quantités mean 5,147,970 printed nowhere in its block, and no"],
                    ["p136/table/r012/moy_1867_1876", "p136/table/r013"]),
    "imp-138-141": (["  FAIL  p138/table/r021/moy_1867_1876 printed mean 4,338,320; nothing recorded on the block ",
                     "  FAIL  p138/table/r020 TOTAUX Quantités mean 1,438,536 printed nowhere in its block, and no"],
                    ["p138/table/r021/moy_1867_1876", "p138/table/r020"]),
}


def test_places_and_what_a_claim_covers():
    assert MF.place("tdc-fr-1867-1876-p1/p0201/table/r031/moy_1867_1876") == "p201/table/r031/moy_1867_1876"
    assert MF.place("p195/table/r018") == "p195/table/r018"
    assert MF.covers("p195/table/r018", "p195/table/r018/moy_1867_1876")          # a claim on a line covers its cells
    assert not MF.covers("p195/table/r018/moy_1867_1876", "p195/table/r018")       # a cell's claim does not cover its line
    assert not MF.covers("p195/table/r01", "p195/table/r018")
    assert not MF.covers("p195/table", "p195/table/r018")                          # never a whole table
    assert MF.page_of("p201/table/r031/x") == 201


@pytest.mark.parametrize("uid", sorted(REFUSED))
def test_the_refused_units_would_be_accepted_pending_only_with_a_claim_on_every_place(uid):
    fails, aside = REFUSED[uid]
    out = "\n".join(f"MISFIT {a} (m{i:03d}): a FAIL of check_tdc" for i, a in enumerate(aside, 1))
    claims = [{"id": f"m{i:03d}", "ref": a} for i, a in enumerate(aside, 1)]
    assert MF.problems("tdc", claims, [("check_tdc.py", 0, out)], fresh=True) == []
    # each refusal's own FAIL places are among those the claims set aside
    assert {MF.place(l.split()[1]) for l in fails} <= {MF.place(a) for a, _ in MF.set_aside(out)}
    # a place set aside that no claim names: refused, whatever the check's exit
    probs = MF.problems("tdc", claims[1:], [("check_tdc.py", 0, out)], fresh=True)
    assert len(probs) == 1 and "which no open claim names" in probs[0] and aside[0] in probs[0]
    # a claim no check set aside: taken back at hand-in, not at a recheck
    extra = claims + [{"id": "m099", "ref": "p999/table/r001"}]
    assert any("m099" in p and "take it back" in p for p in MF.problems("tdc", extra, [("check_tdc.py", 0, out)], fresh=True))
    assert MF.problems("tdc", extra, [("check_tdc.py", 0, out)], fresh=False) == []


def test_a_check_script_sets_aside_only_what_it_is_given(tmp_path, monkeypatch, capsys):
    f = tmp_path / "m.json"
    f.write_text(json.dumps([{"id": "m001", "ref": "p195/table/r018"}]), encoding="utf-8")
    monkeypatch.setenv(MF.ENV, str(f))
    monkeypatch.setattr(MF, "_GIVEN", None)
    assert MF.aside("p195/table/r018/moy_1867_1876", "mean printed nowhere") is True
    assert MF.aside("p195/table/r030", "mean printed nowhere") is False
    assert capsys.readouterr().out.strip() == "MISFIT p195/table/r018/moy_1867_1876 (m001): mean printed nowhere"
    monkeypatch.delenv(MF.ENV)
    monkeypatch.setattr(MF, "_GIVEN", None)
    assert MF.aside("p195/table/r018", "x") is False


# a book check of the tdc shape: a mean printed once over an all-dash block ('-' on r002), which it does not know yet
CHECK = '''import sys
from diga import misfits
bad = 0
for p in sys.argv[1:]:
    if p == "1" and not misfits.aside("p1/t7/r002/maize", "a held '-' mean over an all-dash block: no figure"):
        print("  FAIL  p1/t7/r002/maize a held '-' mean over an all-dash block: no figure"); bad += 1
    if p == "1" and SET_ASIDE_MORE:
        print("MISFIT p1/t7/r001/maize (m009): not claimed")
sys.exit(1 if bad else 0)
'''


def _with_check(tmp_path, more=False):
    src = lib.source_dir("book")
    (src / "check_book.py").write_text(CHECK.replace("SET_ASIDE_MORE", str(more)), encoding="utf-8")
    H.path("book").write_text(READY.format(wave=9).replace(
        "[done]\n", f'[done]\nchecks = ["{sys.executable} library/sources/book/check_book.py {{pages}}"]\n'), encoding="utf-8")


def _hand_in(folder, unit="t7"):
    (folder / "report.md").write_text("did it\nharness: nothing", encoding="utf-8")
    return cli.main(["harness", "done", "book", unit, "--report", str(folder / "report.md")])


CLAIM = ["misfit", "book/p1/t7/r002/maize", "--seen", "200", "--crop", "600:the figure 200, as the line's own",
         "--because", "the check reads a held mean where the print sets this one on its own line"]


def test_a_unit_refused_only_by_the_books_check_is_accepted_with_it_pending_when_it_claims_the_place(book, tmp_path, capsys):  # noqa: F811
    _with_check(tmp_path)
    capsys.readouterr()

    def agent(cmd, prompt, env, folder, timeout):
        with as_agent(env):
            assert _hand_in(folder) == 1
            err = capsys.readouterr().err
            assert "check failed" in err and "dig-a misfit book/pN/EL/ROW[/COL]" in err      # the refusal says how, at the moment
            assert cli.main(CLAIM[:4] + ["--because", "x"]) == 1                              # no look, no claim
            assert cli.main(CLAIM) == 0
            assert cli.main(["misfit", "book", "--taught", "m001", "--how", "x"]) == 1        # a unit does not judge its own claim
            assert _hand_in(folder) == 0
            out = capsys.readouterr().out
            assert "t7 accepted, its book's check pending on 1 place" in out and "p1/t7/r002/maize" in out
        (folder / "transcript.jsonl").write_text(json.dumps({"type": "system", "subtype": "init", "session_id": "s"}) + "\n", encoding="utf-8")
        return 0
    assert runner.run_one("book", "t7", launcher=agent, say=lambda *a: None) == 0
    done = [e for e in H.events("book") if e["event"] == "done"][-1]
    assert done["unit"] == "t7" and done["check_pending"] == ["m001"]
    h, st, _ = H.state("book")
    assert st["t7"]["state"] == "done"
    assert "accepted, check pending: 1 unit (t7) on 1 place" in MF.status_line("book", st)
    assert cli.main(["harness", "status", "book"]) == 0
    assert "accepted, check pending" in capsys.readouterr().out
    # nothing of it is a doubt: no person is asked
    from diga.element import Element
    assert not Element(lib.Ref.parse("book/p1/t7")).state()["issues"]
    # the recheck gives the open claim to the check: the unit still passes while the step has not answered
    assert H.verify("book", st["t7"]["unit"], h) == []
    # the book's step must answer it before its hand-in
    part = "\n".join(MF.step_part("book", st))
    assert "m001 p1/t7/r002/maize" in part and "accepted, check pending" in part
    assert cli.main(["harness", "improve", "book", "--what", "x", "--result", "y", "--not-judged-because", "test"]) == 1
    assert "wait on this step" in capsys.readouterr().err
    # the step finds the check right there: the claim is no longer given, the unit fails again and its refresh list says why
    assert cli.main(["misfit", "book", "--refused", "m001", "--how", "the print shows 2,000; the record holds 200"]) == 0
    assert MF.for_step("book", st) == [] and MF.pending("book", st["t7"]["unit"]) == []
    probs = H.verify("book", st["t7"]["unit"], h)
    assert len(probs) == 1 and probs[0].startswith("check failed")
    ck = refresh.checklist("book", st["t7"]["unit"])
    assert [i for i in ck["items"] if i["kind"] == "misfit" and "m001" in i["what"] and "2,000" in i["what"]]


def test_a_claim_the_step_teaches_the_check_holds_the_unit_to_the_check_as_it_stands(book, tmp_path, capsys):  # noqa: F811
    _with_check(tmp_path)
    assert cli.main(CLAIM) == 0
    h, st, _ = H.state("book")
    assert H.verify("book", st["t7"]["unit"], h, fresh=True) == []
    assert cli.main(["misfit", "book", "--taught", "m001", "--how", "a held '-' over an all-dash block passes"]) == 0
    assert H.verify("book", st["t7"]["unit"], h)[0].startswith("check failed")        # taught in words only: the check still fails
    (lib.source_dir("book") / "check_book.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    assert H.verify("book", st["t7"]["unit"], h) == []                                  # the check reads the shape now
    assert not [i for i in refresh.checklist("book", st["t7"]["unit"])["items"] if i["kind"] == "misfit"]
    assert cli.main(["misfit", "book"]) == 0
    assert "[taught by" in capsys.readouterr().out


def test_hand_in_refuses_what_the_claims_do_not_cover(book, tmp_path, capsys):  # noqa: F811
    _with_check(tmp_path, more=True)                 # the check sets aside a place nobody claimed
    assert cli.main(CLAIM) == 0
    h, st, _ = H.state("book")
    probs = H.verify("book", st["t7"]["unit"], h, fresh=True)
    assert len(probs) == 1 and "p1/t7/r001/maize, which no open claim names" in probs[0]
    _with_check(tmp_path)
    assert cli.main(["misfit", "book/p1/t7/r001/maize", "--seen", "120", "--crop", "600:120", "--because", "y"]) == 0
    probs = H.verify("book", st["t7"]["unit"], h, fresh=True)
    assert len(probs) == 1 and "m002" in probs[0] and "take it back" in probs[0]
    assert cli.main(["misfit", "book", "--withdraw", "m002", "--how", "the check passes there"]) == 0
    assert H.verify("book", st["t7"]["unit"], h, fresh=True) == []
    assert cli.main(CLAIM) == 1                       # one open claim a place
    assert cli.main(["misfit", "book/p1/t7/r009/maize", "--seen", "1", "--crop", "600:1", "--because", "y"]) == 1   # no such line


def test_a_claim_is_only_about_a_books_own_check(book, tmp_path):  # noqa: F811
    H.path("book").write_text(READY.format(wave=9), encoding="utf-8")       # no [done] checks: dig-a's own checks read no claim
    assert cli.main(CLAIM) == 1


def test_listing_claims_reads_only_and_a_claim_writes():
    P = cli.parser()
    assert runner.changes_book(P.parse_args(["misfit", "book"])) is False
    assert runner.changes_book(P.parse_args(["misfit", "book", "--open"])) is False
    assert runner.changes_book(P.parse_args(CLAIM)) is True
    assert runner.changes_book(P.parse_args(["misfit", "book", "--withdraw", "m001", "--how", "x"])) is True


def test_the_book_steps_prompt_lists_the_claims_to_answer(book, tmp_path):  # noqa: F811
    _with_check(tmp_path)
    assert cli.main(CLAIM) == 0
    h, _st, _ = H.state("book")
    run = {"kind": "step", "slug": "book", "unit": None, "dir": str(tmp_path), "started": "2999-01-01T00:00:00+00:00"}
    text = runner.prompt_for(run, h, None)
    assert "m001 p1/t7/r002/maize" in text and "--taught mNNN" in text and "--refused mNNN" in text
    run["started"] = "2000-01-01T00:00:00+00:00"          # a claim made after the step began is the next step's
    assert "m001 p1/t7/r002/maize" not in runner.prompt_for(run, h, None)


# ---- judge 20261130T053643-judge-9f6d: the stop, the hint and the docs ---------------------------------------------------------
# the refusals the units were shown (run transcripts), as dig-a printed them: the five tdc units refused by check_tdc.py alone, the
# two fao-crops-1952 refusals that hold one of dig-a's own problems beside key_form_check.py's, and fao's yield_check.py (right 7/7).
# imp-192-195's cut "lock, and noth" was read as a lock (guide.NOT_A_CHECK): its refusals never counted toward the stop.
SHOWN = {
    "imp-134-137": "imp-134-137 not accepted:\n  check failed: .venv/bin/python library/sources/tdc-fr-1867-1876-p1/check_tdc.py "
                   "134 135 136 137: d on the block",
    "imp-138-141": "imp-138-141 not accepted:\n  check failed: .venv/bin/python library/sources/tdc-fr-1867-1876-p1/check_tdc.py "
                   "138 139 140 141:  on the block \n  FAIL  p138/table/r021/moy_1867_1876 printed mean 4,338,320; nothing recorded "
                   "on the block \n  FAIL  p138/table/r020 TOTAUX Quantités mean 1,438,536 printed nowhere in its block, and no",
    "imp-192-195": "imp-192-195 not accepted:\n  check failed: .venv/bin/python library/sources/tdc-fr-1867-1876-p1/check_tdc.py "
                   "192 193 194 195: lock, and noth\n  FAIL  p195/table/r018 TOTAUX Quantités mean 77,351 printed nowhere in its "
                   "block, and nothi\n  FAIL  p195/table/r030 TOTAUX Quantités mean 146,212 printed nowhere in its block, and noth",
    "imp-200-203": "imp-200-203 not accepted:\n  check failed: .venv/bin/python library/sources/tdc-fr-1867-1876-p1/check_tdc.py "
                   "200 201 202 203:  A|B. Failing:\n  FAIL  p201/table/r031/moy_1867_1876 printed mean - (held for r027..r031, "
                   "taken over r032):\n  FAIL  p203/table/r029/moy_1867_1876 printed mean - (held for r027..r030, taken over r031):",
    "imp-216-219": "imp-216-219 not accepted:\n  check failed: .venv/bin/python library/sources/tdc-fr-1867-1876-p1/check_tdc.py "
                   "216 217 218 219: en over r004):\n  FAIL  p219/table/r013/moy_1867_1876 printed mean - (held for r011..r013, "
                   "taken over r014):\n  FAIL  p219/table/r025/moy_1867_1876 printed mean - (held for r024..r025, taken over r026):",
}
MIXED = {
    "t21-22": "t21-22 not accepted:\n  fao-crops-1952/p55/crops: 6 lines with no figure and no row role (r001, r006, r010, r017, "
              "r031, r054): say what each is: dig-a role fao-crops-1952/p55/crops/ROW --as section --wide (a heading across the "
              "table), item, units, note, total, or data\n  check failed: python3 -I library/sources/fao-crops-1952/key_form_check.py "
              "fao-crops-1952/p54/crops fao-crops-1952/p55/crops fao-crops-1952/p56/crops fao-crops-1952/p57/crops: ide '-': a key on "
              "a dotted cell is rare; if none is printed, dig-a key fao-crops-1952/p57/crops/r013/<col> --remove --seen ...\n"
              "fao-crops-1952/p57/crops: 1 cells in an unexpected form not yet looked at",
    "t39-41": "t39-41 not accepted:\n  fao-crops-1952/p86/crops: 3 lines with no figure and no row role (r002, r031, r034): say what "
              "each is: dig-a role fao-crops-1952/p86/crops/ROW --as section --wide (a heading across the table), item, units, "
              "note, total, or data\n  check failed: python3 -I library/sources/fao-crops-1952/key_form_check.py "
              "fao-crops-1952/p83/crops fao-crops-1952/p84/crops fao-crops-1952/p85/crops fao-crops-1952/p86/crops "
              "fao-crops-1952/p87/crops fao-crops-1952/p87/t41b: rops: 0 cells in an unexpected form not yet looked at\n"
              "fao-crops-1952/p87/crops: 0 cells in an unexpected form not yet looked at\n"
              "fao-crops-1952/p87/t41b: 0 cells in an unexpected form not yet looked at",
}
YIELD = ("t45-46 not accepted:\n  check failed: python3 -I library/sources/fao-crops-1952/yield_check.py fao-crops-1952 92 96: "
         "yield_1950  Tanganyika: area 77, yield 0.9, prod 9 -> prod/area*10 = 1.2\nfao-crops-1952/p96/crops: 51 lines checked, 0 "
         "outside rounding and not yet looked at (note or confirm the yield cell once seen)")


def _parts(shown):
    head, body = shown.split(" not accepted:\n  ", 1)
    i = body.index("check failed: ")
    cmd, said = body[i + len("check failed: "):].split(": ", 1)
    return head, [l.strip() for l in body[:i].splitlines() if l.strip()], cmd, said


def _script(tmp_path, reads):
    p = tmp_path / ("reads.py" if reads else "bare.py")
    p.write_text("from diga import misfits\n" if reads else "import sys\n", encoding="utf-8")
    return str(p)


def _as_now(shown, tmp_path, reads=False, cs=()):
    """The refusal as hand-in prints it now: dig-a's own problems, then the book check's failure rendered by misfits.failed."""
    head, own, cmd, said = _parts(shown)
    cmd = " ".join(_script(tmp_path, reads) if w.endswith(".py") else w for w in cmd.split())
    return f"{head} not accepted:\n  " + "\n  ".join(own + [MF.failed("book", cmd, list(cs), said)])


@pytest.fixture
def run_log(tmp_path, monkeypatch):
    from diga import guide as G
    p = tmp_path / "run" / "guide.jsonl"
    monkeypatch.setattr(G, "_path", lambda: p)
    return G


@pytest.mark.parametrize("uid", sorted(SHOWN))
def test_a_refusal_by_the_books_check_alone_stops_on_a_claim(uid, run_log, tmp_path):
    msg = _as_now(SHOWN[uid], tmp_path)
    assert all(l.startswith("    ") for l in msg.splitlines()[2:])     # the check's own lines are its, not dig-a's problems
    assert run_log.on_refusal("harness", msg) == ""
    stop = run_log.on_refusal("harness", msg)
    assert "on the book's own check" in stop and "dig-a misfit" in stop and "dig-a flag" not in stop
    assert stop.index("First do what it asks") < stop.index("claim each place")


@pytest.mark.parametrize("uid", sorted(MIXED))
def test_a_refusal_that_also_holds_dig_as_own_problem_gets_the_usual_stop(uid, run_log, tmp_path):
    msg = _as_now(MIXED[uid], tmp_path)
    assert run_log.on_refusal("harness", msg) == ""
    stop = run_log.on_refusal("harness", msg)
    assert "dig-a flag" in stop and "gamed" in stop and "dig-a misfit" not in stop


def test_a_misfit_problem_beside_the_check_is_no_book_check_alone(run_log, tmp_path):
    msg = _as_now(SHOWN["imp-200-203"], tmp_path) + ("\n  the book's check set aside p201/table/r031, which no open claim "
                                                     "names (MISFIT p201/table/r031 (m001): x): only a claim …")
    run_log.on_refusal("harness", msg)
    assert "dig-a flag" in run_log.on_refusal("harness", msg)


@pytest.mark.parametrize("shown", [YIELD, SHOWN["imp-200-203"], SHOWN["imp-192-195"]], ids=["fao-yield", "tdc-200", "tdc-192"])
def test_a_check_that_reads_no_claim_sends_the_unit_to_its_own_answers_first(shown, tmp_path):
    msg = _as_now(shown, tmp_path)
    assert msg.index("first do what this check asks") < msg.index("dig-a misfit")
    assert "Only where the print shows the record right and none of its own answers fits" in msg
    assert "never change the record to please it" in msg
    pend = _as_now(shown, tmp_path, cs=[{"id": "m001", "ref": "p96/crops/r010"}])
    assert "first do what this check asks" in pend and "does not read them yet" in pend
    taught = _as_now(shown, tmp_path, reads=True)
    assert "first do what this check asks" not in taught and "accepted with this check pending" in taught


def test_the_docs_say_what_a_book_guards_and_how_a_pending_unit_leaves():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "docs" / "harness.md").read_text(encoding="utf-8")
    sec = text.split("## A book's check that does not fit", 1)[1].split("\n## ", 1)[0]
    assert "only its **shape** FAILs" in sec and "Never an arithmetic FAIL its own evidence rules already answer" in sec
    assert "a check-pending unit is accepted like any other: exports and the viewer do not mark" in sec


def test_a_claim_on_a_place_a_check_that_reads_no_claim_still_fails_is_never_to_take_back(book, tmp_path):  # noqa: F811
    """tdc-fr-1867-1876-p1 exp-338-341 (run 20261130T200252): check_tdc.py reads no claim and failed on the four lines the unit claimed;
    the dry run said of each claim 'no book check failed there … take it back'. While a check fails the claims stand, and the
    refusal says to keep them for the book's step; a claim is idle only where every check passes."""
    src = lib.source_dir("book")
    (src / "check_book.py").write_text("import sys\nprint('FAIL p1/t7/r002/maize a held mean')\nsys.exit(1)\n", encoding="utf-8")
    H.path("book").write_text(READY.format(wave=9).replace(
        "[done]\n", f'[done]\nchecks = ["{sys.executable} library/sources/book/check_book.py {{pages}}"]\n'), encoding="utf-8")
    assert cli.main(CLAIM) == 0
    h, st, _ = H.state("book")
    probs = H.verify("book", st["t7"]["unit"], h, fresh=True)
    assert len(probs) == 1 and probs[0].startswith("check failed")
    assert not [p for p in probs if "take it back" in p]
    assert "does not read them yet" in probs[0] and "m001" in probs[0] and "never take back a claim" in probs[0]
    # the same claim where every check passes: idle, taken back at hand-in
    (src / "check_book.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    probs = H.verify("book", st["t7"]["unit"], h, fresh=True)
    assert len(probs) == 1 and "m001" in probs[0] and "take it back" in probs[0]
    assert MF.problems("book", [{"id": "m001", "ref": "p1/t7/r002"}], [("c.py", 1, "FAIL")], fresh=True) == []
