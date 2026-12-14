"""`dig-a harness runs SLUG --time`: where a unit run's minutes and dollars went. The data are cuts of real runs (tests/data/timesplit,
a few dozen transcript records each; run.json's dollars and turns are those of the cut):
- tdc 20261127T114535-imp-052-053-4047: two commands sent in one request run at once (150 s each), a chained command, a loop;
- tdc 20261127T114607-imp-066-069-d6ea: a shell function wrapping `dig-a confirm`, called eleven times in one command;
- tdc 20261129T125500-imp-134-137-09c5: the refused hand-in of that unit, `D=.venv/bin/dig-a` and `run(){ $D "$@"; }`, the book's check_tdc.py;
- censo-ejidal-mx-1935 20261129T115913-p134-135-c319: a run on the CSIC gateway (no token use in its transcript), an `eval` loop."""
import json
import shutil
from pathlib import Path

import pytest

from diga import cli, cost, timesplit as T
from diga.shellwords import simple_commands

DATA = Path(__file__).parent / "data" / "timesplit"
OVERLAP = DATA / "tdc-20261127T114535-imp-052-053-4047"
FUNCTION = DATA / "tdc-20261127T114607-imp-066-069-d6ea"
REFUSED = DATA / "tdc-20261129T125500-imp-134-137-09c5"
GATEWAY = DATA / "censo-20261129T115913-p134-135-c319"
ALL = [OVERLAP, FUNCTION, REFUSED, GATEWAY]


@pytest.fixture(autouse=True)
def _pages(monkeypatch):
    monkeypatch.setattr(T, "_pages", lambda slug: {"imp-052-053": 2, "imp-066-069": 4, "imp-134-137": 4, "p134-135": 2})


def measured(d):
    raw = T.read_run(d)
    return raw, T.measure(raw)


def keys(parts):
    return [(p.key, p.kind, p.times) for p in parts]


def row(rep, d):
    rid = json.loads((d / "run.json").read_text())["id"]
    return next(r for r in rep["runs"] if r["id"] == rid)


# ---- the time accounting

def test_two_commands_at_once_share_the_moment_and_the_model_comes_first():
    raw, m = measured(OVERLAP)
    a, b = (c for c in m["calls"] if c["dt"] > 140)
    assert (round(a["dt"], 1), round(b["dt"], 1)) == (149.4, 153.9)
    model = T._merge([(g["start"], g["last"]) for g in raw["msgs"].values()])
    starts = [x for x, _ in model]
    both = (max(a["t0"], b["t0"]), min(a["t1"], b["t1"]))
    free = lambda x, y: (y - x) - T._inside(model, starts, x, y)
    shared = free(*both) / 2
    assert a["wall"] == pytest.approx(free(a["t0"], both[0]) + shared + free(both[1], a["t1"]), abs=0.01)
    assert b["wall"] == pytest.approx(free(b["t0"], both[0]) + shared + free(both[1], b["t1"]), abs=0.01)
    assert a["wall"] + b["wall"] == pytest.approx(free(min(a["t0"], b["t0"]), max(a["t1"], b["t1"])), abs=0.01)
    assert a["wall"] < a["dt"] / 2 + 1


def test_every_second_of_the_run_is_counted_once():
    for d in ALL:
        _, m = measured(d)
        assert sum(c["wall"] for c in m["calls"]) + m["model"] + m["nothing"] == pytest.approx(m["total"], abs=0.05), d.name
        assert 0 < m["thinking"] <= m["model"]


def test_a_chained_command_is_shared_among_its_parts_by_what_each_takes_alone():
    raw, m = measured(OVERLAP)
    W = T.weights([m])
    chained = next(c for c in m["calls"] if c["dt"] > 140 and len(c["parts"]) > 1)
    assert [p.key for p in chained["parts"]] == ["readings", "check", "book check_tdc.py", "first-look"]
    shares = dict((p.key, s) for p, s in T._split(chained, W))
    assert sum(shares.values()) == pytest.approx(1)
    assert shares["readings"] / shares["check"] == pytest.approx(W["readings"] / W["check"])
    rep = T.build([OVERLAP])
    r = rep["runs"][0]
    assert sum(r["wall_min"].values()) * 60 == pytest.approx(m["total"], abs=0.5)


def test_a_command_run_alone_three_times_is_measured_not_fitted():
    rows = [{"calls": [{"dt": dt, "parts": [T.Part("pin", T.BOXES)]} for dt in (4.0, 5.0, 6.0)]
                      + [{"dt": 30.0, "parts": [T.Part("pin", T.BOXES), T.Part("fix", T.SETTLE)]}]}]
    W = T.weights(rows)
    assert W["pin"] == 5.0
    assert W["fix"] == pytest.approx((0.5 * 1.0 + 25.0) / 1.5)


def test_commands_sent_to_the_background_together_count_once_for_their_time():
    rows = [{"calls": [{"dt": 40.0, "parts": T.parts_of("Bash", {"command": "for p in 1 2 3 4; do .venv/bin/dig-a read b/p$p > o$p 2>&1 & done; wait"})}]
                      + [{"dt": 40.0, "parts": [T.Part("read", T.READERS)]}] * 3}]
    assert keys(rows[0]["calls"][0]["parts"]) == [("read", T.READERS, 4)]
    assert T._load(rows[0]["calls"][0]["parts"][0]) == 1


# ---- what a command is for

def test_a_variable_and_a_function_standing_for_dig_a():
    _, m = measured(REFUSED)
    first = m["calls"][0]
    assert first["inp"]["command"].startswith('cd /workspace/dig-a; B=tdc-fr-1867-1876-p1; D=.venv/bin/dig-a; run(){ $D "$@"')
    assert [p.key for p in first["parts"]] == ["confirm", "decide", "decide", "harness done --dry-run"]
    assert first["parts"][0].words[:2] == ("confirm", "tdc-fr-1867-1876-p1/p135/table/r025")


def test_a_function_called_eleven_times():
    _, m = measured(FUNCTION)
    c = max(m["calls"], key=lambda c: c["dt"])
    assert c["inp"]["command"].splitlines()[1].startswith("c(){ .venv/bin/dig-a confirm $P/$1")
    assert [p.key for p in c["parts"]] == ["confirm"] * 11 + ["issues"]
    assert {p.kind for p in c["parts"][:11]} == {T.SETTLE}


def test_a_loop_counts_each_round_and_the_book_script_is_the_book_own():
    _, m = measured(REFUSED)
    c = m["calls"][1]
    assert c["inp"]["command"].split(";")[3].strip() == "for p in 134 135 136 137"
    assert keys(c["parts"])[:3] == [("check", T.CHECKS, 4), ("issues", T.FIND, 4), ("book check_tdc.py", T.BOOK, 1)]


def test_an_alias_and_a_variable_with_braces():
    parts = T.parts_of("Bash", {"command": "alias d='.venv/bin/dig-a'; d view b/p1 --cells | head -3; X=.venv/bin/dig-a; ${X} pin b/p1 --faults"})
    assert keys(parts) == [("view", T.MAKE_PICS, 1), ("pin (look only)", T.BOXES, 1)]


def test_a_command_it_does_not_know_is_said_with_its_count():
    rep = T.build([GATEWAY])
    r = rep["runs"][0]
    assert r["unknown"] == {"unknown: eval": 3}
    assert rep["set"]["unknown"] == {"unknown: eval": 3}
    assert "  commands not known to this count (classed as unknown): eval (3)" in T.lines(rep)


def test_shell_filters_and_plumbing_carry_no_time_of_their_own():
    parts = T.parts_of("Bash", {"command": "cd /x && .venv/bin/dig-a issues b/p1 2>&1 | grep open | head -5; echo done"})
    assert keys(parts) == [("issues", T.FIND, 1)]
    assert keys(T.parts_of("Bash", {"command": "sleep 30"})) == [("sleep", T.WAIT, 1)]
    assert keys(T.parts_of("Bash", {"command": "wait"})) == [("wait", T.WAIT, 1)]


def test_every_dig_a_command_has_a_purpose_in_the_table():
    _, choices = T._parser()
    for name in choices:
        assert T._dig_a([name], 1).kind in T.KINDS, name


def test_reading_a_picture_docs_or_the_run_folder():
    assert keys(T.parts_of("Read", {"file_path": "/l/cache/b/cells_1.png"})) == [("opening a picture", T.OPEN_PICS, 1)]
    assert T.parts_of("Read", {"file_path": "/f/docs/commands.md"})[0].kind == T.HELP
    assert T.parts_of("Bash", {"command": "cat library/runs/b/R1/x.txt"}, "R1")[0].kind == T.OWN


def test_heredoc_bodies_are_not_commands():
    cmds = simple_commands("python3 - <<'EOF'\nimport os\nos.system('dig-a fix x')\nEOF\nls")
    assert [c.words for c in cmds] == [["python3", "-"], ["ls"]]


# ---- a refused run, hand-in

def test_a_refused_hand_in_says_what_the_refusal_named():
    rep = T.build([REFUSED])
    r = rep["runs"][0]
    assert not r["accepted"]
    assert (r["dry_runs"], r["hand_ins"]) == (2, ["refused"])
    assert r["last_refusal"][0].startswith("check failed: .venv/bin/python library/sources/tdc-fr-1867-1876-p1/check_tdc.py 134 135 136 137")
    text = "\n".join(T.lines(rep))
    assert "NOT accepted" in text and "real attempts: refused" in text and "the last refusal named: check failed" in text


def test_look_only_commands_run_again_with_nothing_changed():
    def call(cmd, t):
        return {"tool": "Bash", "t0": t, "dt": 1.0, "wall": 1.0, "msg": "m", "in_chars": 1, "imgs": 0, "err": False, "text": "", "id": cmd + str(t),
                "parts": T.parts_of("Bash", {"command": cmd})}
    calls = [call(".venv/bin/dig-a issues b/p1", 0), call(".venv/bin/dig-a issues b/p1 | head", 1),
             call(".venv/bin/dig-a pin b/p1", 2), call(".venv/bin/dig-a issues b/p1", 3), call(".venv/bin/dig-a issues b/p1", 4)]
    raw = {"run": {"id": "x", "exit": 0}, "id": "x", "msgs": {"m": {"calls": [c["id"] for c in calls], "usage": {}, "model": None}}, "result": {}}
    m = {"calls": calls, "total": 5.0, "model": 0.0, "thinking": 0.0, "nothing": 0.0}
    assert T.summarise(raw, m, {}, {})["again"] == 2


# ---- dollars, and the gateway

def test_dollars_by_purpose_add_up_to_the_run():
    rep = T.build([FUNCTION, OVERLAP])
    for d in (FUNCTION, OVERLAP):
        r = row(rep, d)
        assert sum(r["usd_by"].values()) == pytest.approx(r["usd"], abs=0.01)
        assert r["usd_by"][T.SETTLE if d == FUNCTION else T.READERS] > 0


def test_a_gateway_run_costs_nothing_and_says_what_is_missing():
    run = json.loads((GATEWAY / "run.json").read_text())
    assert run["gateway"] and run["cost_usd"] > 100
    rep = T.build([GATEWAY])
    r = rep["runs"][0]
    assert (r["usd"], r["usd_by"], r["peak_context"], r["priced"]) == (0.0, None, None, False)
    text = "\n".join(T.lines(rep))
    assert "$0 (gateway)" in text and "no token use" in text and "context not recorded" in text
    assert "$204" not in text and "$0.00" not in text


def test_set_dollars_per_accepted_page_counts_refused_units():
    rep = T.build([FUNCTION, REFUSED])
    s = rep["set"]
    paid = sum(r["usd"] for r in rep["runs"])
    assert s["usd_per_accepted_page"] == pytest.approx(paid / 4)
    assert s["accepted"] == 1


# ---- the command

@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    for d in (OVERLAP, FUNCTION, REFUSED):
        rid = json.loads((d / "run.json").read_text())["id"]
        shutil.copytree(d, tmp_path / "library" / "runs" / "tdc-fr-1867-1876-p1" / rid)
    (tmp_path / "library" / "sources" / "tdc-fr-1867-1876-p1").mkdir(parents=True)
    (tmp_path / "library" / "sources" / "tdc-fr-1867-1876-p1" / "source.json").write_text(json.dumps({"slug": "tdc-fr-1867-1876-p1"}))
    return tmp_path


def test_harness_runs_time_picks_runs_by_id_or_prefix(library, capsys, monkeypatch):
    monkeypatch.setattr(cli.lib, "source", lambda s: {"slug": s})
    assert cli.main(["harness", "runs", "tdc-fr-1867-1876-p1", "--time", "20261127T11", "--json"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert sorted(r["unit"] for r in rep["runs"]) == ["imp-052-053", "imp-066-069"]
    assert cli.main(["harness", "runs", "tdc-fr-1867-1876-p1", "--time"]) == 0
    out = capsys.readouterr().out
    assert "imp-134-137  (run 20261129T125500-imp-134-137-09c5)" in out and "imp-066-069" not in out
    assert "ALL 1 RUNS: 0 accepted" in out


def test_each_command_time_says_whether_it_was_measured_or_estimated():
    rep = T.build([OVERLAP, FUNCTION, REFUSED])
    by = {c["key"]: c for r in rep["runs"] for c in r["commands"]}
    assert by["opening a picture"]["measured_from"] == 3
    assert by["confirm"]["measured_from"] is None
    text = "\n".join(T.lines(rep))
    assert "s a use, estimated from chained calls)" in text
    assert T._how(by["opening a picture"]) == "measured: median of 3 runs alone"
    assert "% of command time is in chained calls" in text and "(estimate: each request's cost is shared" in text


def test_the_share_of_command_time_in_chained_calls():
    rep = T.build([FUNCTION])
    _, m = measured(FUNCTION)
    chained = sum(c["wall"] for c in m["calls"] if len({p.key for p in c["parts"]}) > 1)
    assert rep["runs"][0]["chained_share"] == pytest.approx(chained / sum(c["wall"] for c in m["calls"]), abs=0.001)
    alone = {c["key"]: c["alone_min"] for c in rep["runs"][0]["commands"]}
    assert alone["confirm"] == 0.0


def test_the_model_line_names_writing_and_the_service_latency():
    assert T.WRITE == "model writing, or the service's latency"


def test_repeats_counted_both_ways():
    def call(cmd, t):
        return {"tool": "Bash", "t0": t, "dt": 1.0, "wall": 1.0, "msg": "m", "in_chars": 1, "imgs": 0, "err": False, "text": "", "id": cmd + str(t),
                "parts": T.parts_of("Bash", {"command": cmd})}
    calls = [call(".venv/bin/dig-a view b/p1 --box 0 0 10 10", 0), call(".venv/bin/dig-a view b/p1 --box 0 0 20 20", 1),
             call(".venv/bin/python library/sources/b/fix.py 1", 2), call(".venv/bin/dig-a view b/p1 --box 0 0 20 20", 3),
             call(".venv/bin/dig-a pin b/p1", 4), call(".venv/bin/dig-a view b/p1 --box 0 0 20 20", 5)]
    raw = {"run": {"id": "x", "exit": 0}, "id": "x", "msgs": {"m": {"calls": [c["id"] for c in calls], "usage": {}, "model": None}}, "result": {}}
    m = {"calls": calls, "total": 6.0, "model": 0.0, "thinking": 0.0, "nothing": 0.0}
    r = T.summarise(raw, m, {}, {})
    assert (r["again"], r["again_same_pages"]) == (0, 2)
