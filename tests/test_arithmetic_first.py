"""R132: arithmetic needs no agent. The cells a believed sum settles are a refresh kind (`settle`) that dig-a runs itself before a
refresh's agent starts and before a triage looks; restorations resting on `same:` to another column of their own line are the
kind `same`. On the real rows of tabgencom-fr-1928-p1 p208/left (r038: 96 + 1.494 = 1.590, left 'last digit smudged' for a person)
and p163/left (r011: 181.73? under 161.878 + 19.858). No real agent is launched."""
import json
import os

from diga import harness as H, lib, refresh, runner, settling
from diga.element import Element
from test_r132 import _typed_doubt, book  # noqa: F401  (book is a fixture: the real rows)
from test_settling import _end

HARNESS = """
[book]
slug = "book"
wave = 4
[plan]
status = "ready"
[method]
summary = "typed by hand"
[done]
coverage_no_unheld_lines = false
[[unit]]
id = "plan"
pages = []
kind = "plan"
[[unit]]
id = "u163"
title = "p163"
pages = [163]
[[unit]]
id = "u208"
title = "p208"
pages = [208]
"""


def _accepted():
    H.path("book").write_text(HARNESS, encoding="utf-8")
    for u in ("u163", "u208"):
        lib.append_jsonl(H.log_path("book"), lambda ex, u=u: {"event": "done", "unit": u, "at": lib.now(), "by": "test"})
    return {u["id"]: u for u in H.load("book")["unit"]}


def test_the_refresh_list_has_the_two_kinds_and_dig_a_runs_the_bulk_settle_itself(book):
    el = book("p208/left")
    ids = [_typed_doubt(el, "cg_brut"), _typed_doubt(el, "cs_brut")]
    units = _accepted()
    assert H.CATCH_UP["evidence_settles"] == ["settle"] and H.CATCH_UP["same_claims"] == ["same"]
    assert {"settle", "same"} <= set(refresh.KINDS) and refresh.ITEM_SINCE["settle"] == refresh.ITEM_SINCE["same"] == 26 <= refresh.CHECKLIST
    item, = [it for it in refresh.checklist("book", units["u208"])["items"] if it["kind"] == "settle"]
    assert item["where"] == "book/p208/left" and item["cells"] == ["r038/cg_brut", "r038/cs_brut"] and item["mechanical"]
    assert all(i in item["what"] for i in ids) and "--settle-strong" in item["fix"] and "arithmetic" in item["why"]
    held, = [it for it in refresh.checklist("book", units["u163"])["items"] if it["kind"] == "settle"]
    assert "181.73? (to use 181.736)" in held["what"]
    assert [l for l in refresh.settle_lines("book", units["u208"]) if "[settle] r038/cg_brut 1.494 stands" in l]
    # no agent is needed for it: the command is in what dig-a runs itself before a refresh's agent starts, under dig-a's own name
    run = runner.new_run("refresh", "book", "u208")
    by = runner.arithmetic_by(run)
    assert by == f"dig-a bulk settle (arithmetic, before refresh {run['id']})"
    assert runner.mechanical_plan("book", "u208", run)[-1] == ["dig-a", "readings", "book/p208/left", "--settle-strong", "--apply", "--by", by]


def test_a_correction_that_rests_on_a_checked_relation_is_not_asked_for_seen_at_a_refreshs_hand_in():
    """The bulk settle corrects a figure to the value the readings and a sum give, claiming no look (R131): its relation is what it
    rests on. A refresh that ran it was refused for 'corrections without --seen'."""
    by_sum = {"event": "correct", "seen": None, "fact": {"act": "corrected", "evidence": [{"kind": "relation", "expr": "r001 + r002 = r003", "holds": True}]}}
    by_nothing = {"event": "correct", "seen": None, "fact": {"act": "corrected", "evidence": [{"kind": "read", "reader": "vlm", "value": "12"}]}}
    assert refresh.by_arithmetic(by_sum) and not refresh.by_arithmetic(by_nothing) and not refresh.by_arithmetic({"event": "correct"})
    assert not refresh.by_arithmetic({"fact": {"evidence": [{"kind": "relation", "expr": "r001 = r002", "holds": False}]}})
    assert refresh.refresh_problems({"unseen": ["book/p1/t/r001/a '1' -> '4'"]})[0].startswith("corrections without --seen (what is printed), a relation dig-a checked or a move it checked")


def test_the_loop_does_the_arithmetic_itself_before_the_triage_looks(book):
    el = book("p208/left")
    ids = [_typed_doubt(el, "cg_brut"), _typed_doubt(el, "cs_brut")]
    _accepted()
    seen = {}

    def agent(cmd, prompt, env, folder, timeout):
        run = runner.find_run(env["DIGA_RUN"])
        assert run["kind"] == "triage"
        seen.update(prompt=prompt, open=[i["id"] for i in el.state()["issues"].values() if i.get("open")])
        return _end(folder, {"actions": [], "summary": "nothing left", "not_verified": "-"})
    out = []
    assert settling.run("book", rounds=1, triage_only=True, catch_up=False, launcher=agent, say=lambda *a: out.extend(map(str, a))) == 0
    text = "\n".join(out)
    # before the agent started: both doubts closed on the sum, the held digit restored, by dig-a under its own name
    assert seen["open"] == [] and "dig-a's own arithmetic on 2 tables that hold a leftover" in text and "0 corrected, 2 settled, 1 restored from evidence" in text
    st = el.state()
    assert all(st["issues"][i]["outcome"] == "closes now" and st["issues"][i]["settlements"][-1]["by"].startswith("dig-a bulk settle (arithmetic, before triage ") for i in ids)
    held = Element(lib.Ref.parse("book/p163/left"))
    assert held.state()["rows"]["r011"]["cg_brut"] == "181.73?"                          # the cell keeps what is printed
    from diga import settles
    assert settles.restored(held, held.state(), "r011", "cg_brut") == "181.736"
    # the triage is given what arithmetic left, and is told so
    assert "Arithmetic is done: before you, dig-a itself ran the bulk settle" in seen["prompt"] and "2 tables that hold a leftover" in seen["prompt"]
    assert "0 entries wait" in seen["prompt"] and "r038" not in seen["prompt"].split("What is left")[1].split("Arithmetic is done")[0]
    # counted apart: what arithmetic settled is not the triage's
    folder = next((runner.runs_root() / "book").glob("*-settle"))
    rec = json.loads((folder / "loop.json").read_text(encoding="utf-8"))["rounds"][0]
    ar = rec["arithmetic"]
    assert (rec["left"], ar["before"], ar["after"], ar["settled"], ar["tables"]) == (3, 3, 0, 3, 2) and ar["recorded"]["closed"] == {"closes now": 2}
    assert (ar["corrected"], ar["restored"]) == (0, 1) and ar["recorded"]["claims"] == {"sum": 1}
    assert (rec["triage_did"]["before"], rec["triage_did"]["after"], rec["triage_did"]["recorded"]["events"]) == (0, 0, {})
    assert json.loads((folder / "round-1" / "before-arithmetic.json").read_text(encoding="utf-8"))["total"] == 3
    assert json.loads((folder / "round-1" / "leftovers.json").read_text(encoding="utf-8"))["total"] == 0
    assert "--settle-strong --apply" in (folder / "round-1" / "arithmetic.log").read_text(encoding="utf-8")
    md = (folder / "settled.md").read_text(encoding="utf-8")
    assert "dig-a's own arithmetic before the triage (the bulk settle on the 2 tables that hold a leftover, no agent" in md and "3 entries -> 0: 3 settled" in md


def test_a_unit_behind_only_for_arithmetic_gets_no_refresh_run(book, monkeypatch):
    el = book("p208/left")
    _typed_doubt(el, "cg_brut")
    _accepted()
    monkeypatch.setattr(settling, "behind_now", lambda slug: {"u208": {"settle": 1}, "u163": {"settle": 1, "names": 2}})
    kinds = []

    def agent(cmd, prompt, env, folder, timeout):
        run = runner.find_run(env["DIGA_RUN"])
        kinds.append((run["kind"], run.get("unit")))
        return _end(folder, {"actions": [], "summary": "s", "not_verified": "-"} if run["kind"] == "triage" else None)
    out = []
    settling.run("book", rounds=1, launcher=agent, say=lambda *a: out.extend(map(str, a)))
    assert kinds == [("refresh", "u163"), ("triage", None)]          # u208 waits for no agent: the arithmetic before the triage does it
    assert "1 of them only for cells arithmetic settles, which dig-a does itself before the triage (no refresh run); refreshing 1" in "\n".join(out)
    assert os.environ.get("DIGA_RUN") is None


# ---- with no agent, no figure is changed ---------------------------------------------------------------------------------------------

from test_aligned import p20  # noqa: E402,F401  (a fixture: the five readings of TDC pdf 20)

HARNESS_P20 = HARNESS.split("[[unit]]\nid = \"u163\"")[0] + "[[unit]]\nid = \"u1\"\ntitle = \"p1\"\npages = [1]\n"


def test_with_no_agent_the_bulk_settle_changes_no_figure(p20, tmp_path):
    """tdc-fr-1867-1876-p1 pdf 20: the bulk settle's plan corrects figures to the value a sum and readings give (157 -> 137,
    2,463 -> 2,460), and r042/1871 prints 186 under 181 + 7 where two readings gave 188. An agent that runs the command has read
    its dry run; dig-a alone, before a triage or a refresh's agent, has not: it applies nothing on a table where a figure would
    change. On 2026-11-26 the plan held 127 corrections over the book's 186 tables, none over seven other books."""
    from diga import aligned
    el, _ids = p20
    d = el.issue("r015", "1876", "reading x has '2,390' here", "test", found_by="disagreement:vlm-x")
    plan = aligned.settle_plan(el)
    fixes = [x for x in plan if x["act"] == "fix"]
    assert len(fixes) >= 2 and any(x["act"] == "close" for x in plan)
    before = {(x["row"], x["col"]): el.state()["rows"][x["row"]][x["col"]] for x in fixes}
    H.path("book").write_text(HARNESS_P20, encoding="utf-8")
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "done", "unit": "u1", "at": lib.now(), "by": "test"})
    run = runner.new_run("triage", "book", None)
    run.update(status="running", pid=os.getpid())
    runner.save_run(run)
    L = {"classes": {"doubt": {"cells": [{"ref": "book/p1/table", "row": "r015", "col": "1876", "page": 1}]}}}
    said = []
    with runner.unit_lock("book", runner.TRIAGE_LOCK, run["id"]):
        ar = settling.arithmetic("book", run, L, tmp_path, say=lambda *a: said.extend(map(str, a)))
    st = el.state()
    assert (ar["tables"], ar["would_correct"], ar["left"]) == (1, len(fixes), ["book/p1/table"])
    assert (ar["corrected"], ar["settled"], ar["restored"], ar["failed"]) == (0, 0, 0, [])
    assert {k: st["rows"][k[0]][k[1]] for k in before} == before and st["issues"][d["id"]]["open"]          # nothing applied on the table
    assert not [e for e in el.events() if str(e.get("by") or "").startswith(runner.ARITHMETIC_BY)]
    log = (tmp_path / "arithmetic.log").read_text(encoding="utf-8")
    assert f"not applied on this table: it would also correct {len(fixes)} figures" in log and "dry run" in log and "--apply" not in log.split("\n")[0]
    assert f"nothing applied on 1 tables where it would also correct {len(fixes)} figures with no look: book/p1/table" in "\n".join(said)
    assert "a correction is an agent's: dig-a reconcile REF" in settling.left_line(ar)
    # the triage is told which tables, and to look first
    brief = settling.triage_brief("book", {"total": 1, "pages": 1, "complaints": [], "counted": "once a page", "classes": {}}, "left.json", [], arith=ar)
    assert f"it would also correct {len(fixes)} figures" in brief and "dig-a applied nothing there, because a correction is an agent's (book/p1/table)" in brief
    # a refresh's mechanical plan goes the same way
    one = runner.bulk_settle(run, "book/p1/table")
    assert one["would_correct"] == len(fixes) and one["corrected"] == 0 and not one["failed"]
