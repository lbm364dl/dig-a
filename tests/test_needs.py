"""R121: a command says what it requires at the moment it is typed: one declaration (the parser and needs.NEEDS) read by the parser,
--help, the usage sheet and the refusal. The command lines are the ones units typed in the evening wave of 2026-11-29
(tdc-fr-1867-1876-p1, imp-158-161 to imp-186-187), where 133 refused attempts showed as 5 failed calls."""
import argparse
import json

import pytest

from diga import argforms, cli, needs, runner, timesplit
from tests.test_diga import library  # noqa: F401  (the fixture)

B = "tdc-fr-1867-1876-p1"


@pytest.fixture(autouse=True)
def _own_library(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    (tmp_path / "library" / "sources").mkdir(parents=True)


def _sub(name):
    act = next(a for a in cli.parser()._actions if isinstance(a, argparse._SubParsersAction))
    return act.choices[name]


def _refused(argv, capsys):
    with pytest.raises(SystemExit) as e:
        cli._parse(argv)
    assert e.value.code == 2
    return capsys.readouterr().err.strip().splitlines()[-1]


def _missing(argv, capsys):
    capsys.readouterr()
    assert cli.main(argv) == 1
    return capsys.readouterr().err.strip().splitlines()[-1]


# ---- 1. what a command requires: required in the parser, shown first in --help, said as "missing: --X (what, e.g.)" ----

def test_hold_requires_why_and_evidence_and_says_so_first(capsys):
    help_ = _sub("hold").format_help()
    assert help_.splitlines()[0].startswith("required: REF --seen --use --why --evidence")
    err = _refused(["hold", f"{B}/p162/table/r012/moy_1847_1856", "--to", "13,?02", "--use", "13,002", "--seen",
                    "the second digit is cut through by the gutter", "--decision", "held"], capsys)
    assert err.startswith("dig-a hold: error: missing: --why (") and "--evidence (" in err
    assert "edge-cut" in err and "no-support" in err          # the closed lists, at the moment they are needed


def test_a_new_limit_without_seen_says_missing_not_in_words(capsys):
    err = _missing(["limit", B, "--pages", "162,164,166", "--column", "moy_1847_1856", "--why", "edge-cut",
                    "--what", "the leading digits of each figure"], capsys)
    assert err.startswith("dig-a: missing: --seen (") and "a new limit" in err
    a = cli._parse(["limit", B, "--pages", "162", "--column", "c", "--why", "edge-cut", "--what", "leading digits shown", "--seen", "short"])
    assert a.seen == "short"                  # given but too short is the rule about its wording, said by limits.add


def test_fix_with_another_cell_needs_what_is_printed_there(capsys):
    err = _missing(["fix", f"{B}/p174/table/r001/1876", "--to", "3,938", "--seen", "3,938", "--reason", "an S-shaped 8",
                    "--with", "r002/1876=15,752"], capsys)
    assert err.startswith("dig-a: missing: --seen-with (")


def test_decide_and_hold_need_a_field_or_a_decision(capsys):
    err = _missing(["decide", f"{B}/p169/table/r009/1870", "--use", "2,098"], capsys)
    assert "missing: one of --decision (" in err and "--relation" in err
    err = _missing(["hold", f"{B}/p176/table/r004/1872", "--to", "376,?59", "--use", "376,559", "--seen", "the fourth digit is blotted",
                    "--why", "smudge", "--evidence", "column-sum"], capsys)
    assert "missing: one of --decision (" in err


def test_conditional_needs_apply_only_when_their_condition_holds(capsys):
    cli._parse(["refs", f"{B}/p150", "--open"])                       # no --add: nothing more needed
    err = _missing(["refs", f"{B}/p150/table/r001", "--add", "--kind", "note", "--printed", "(1)"], capsys)
    assert "missing: one of --to (" in err and err.endswith("needed when --add")
    capsys.readouterr()
    cli.main(["harness", "done", B, "imp-158-161", "--dry-run"])
    assert "missing" not in capsys.readouterr().err
    assert "missing: --report" in _missing(["harness", "done", B, "imp-158-161"], capsys)


def test_every_need_names_flags_its_command_has():
    for name, ns in needs.NEEDS.items():
        own = {o for a in _sub(name)._actions for o in a.option_strings} | {a.dest for a in _sub(name)._actions if not a.option_strings}
        for n in ns:
            assert set(n.flags) <= own, (name, set(n.flags) - own)
            assert n.by_state or n.test is not None or n.any, (name, n)


def test_every_help_starts_with_required():
    for name in needs.UNIT:
        assert _sub(name).format_help().startswith("required: "), name


def test_a_state_need_is_said_in_the_same_form(library):       # noqa: F811
    assert cli.main(["flag", "book/p1/t7/r002/maize", "--reason", "looks off", "--why", "look-alike"]) == 0
    e = needs.refuse("decide", "evidence")
    assert str(e).startswith("missing: --evidence (")


# ---- 3. a flag the command does not have: the nearest one it has ----

@pytest.mark.parametrize("argv,said", [
    (["decide", f"{B}/p169/table/r009/1870", "--reason", "ten years with the held digits"], "decide has no --reason: --decision is its free text"),
    (["hold", f"{B}/p1/t/r001/c", "--seen", "x", "--use", "1", "--why", "faint", "--evidence", "ocr", "--decision", "d", "--note", "n"],
     "hold has no --note: --reason or --decision is its free text"),
    (["confirm", f"{B}/p1/t/r001/c", "--seen", "x", "--reason", "r"], "confirm has no --reason: --note is its free text"),
    (["issues", f"{B}/p1/t", "--id", "i004"], "issues has no --id; its flags: --all, --by-weight, --decided"),
    (["view", f"{B}/p1/t", "--reason", "x"], "view has no --reason; its flags:"),
])
def test_a_flag_it_does_not_have_names_the_nearest(argv, said, capsys):
    err = _refused(argv, capsys)
    assert "unrecognized arguments" in err and said in err, err


# ---- 2. one written form for the same thing, one parser for each kind of argument ----

@pytest.mark.parametrize("typed,canon", [("r036:r039", "r036..r039"), ("r001:r001", "r001"), ("r010-r020,r031", "r010..r020,r031"),
                                         ("r004..r009", "r004..r009"), ("r004 .. r009", "r004..r009"), ("r004–r009", "r004..r009")])
def test_rows_take_every_unambiguous_form(typed, canon):
    assert argforms.rows(typed) == canon


def test_rows_refuse_what_is_no_line():
    with pytest.raises(argparse.ArgumentTypeError):
        argforms.rows("1:3")
    order = ["r001", "r002", "r003", "r004"]
    assert argforms.expand_rows("r003:r002", order) == ["r002", "r003"]
    with pytest.raises(Exception, match="no line r009"):
        argforms.expand_rows("r001..r009", order)
    with pytest.raises(Exception, match="one run of lines"):
        argforms.expand_rows("r001,r003", order, one=True)


def test_every_rows_flag_reads_the_same_forms():
    for name in ("show", "readings", "confirm", "diagnose", "move", "slips", "part"):
        a = cli._parse([name, f"{B}/p176/table"] + (["READING", "--reason", "r"] if name == "adopt" else [])
                       + ["--rows", "r036:r039"] + (["--seen", "s"] if name == "confirm" else []) + (["--answers", "i001"] if name == "move" else [])
                       + (["--kind", "shift", "--shift", "1", "--crop", "300: r036/1870=1"] if name == "diagnose" else [])
                       + (["--map", "r036/a>r037/a"] if name == "move" else []) + (["--of", "m001"] if name == "part" else []))
        assert a.rows == "r036..r039", name


@pytest.mark.parametrize("argv,dest,want", [
    (["map-set", B, "m105", "--add-pages", "162,163,164,165"], "add_pages", [162, 163, 164, 165]),
    (["map-set", B, "m105", "--add-pages", "98-101"], "add_pages", [98, 99, 100, 101]),
    (["map-set", B, "m105", "--add-pages", "90", "91"], "add_pages", [90, 91]),
    (["find", B, "TOTAUX", "--pages", "30-33"], "pages", [30, 33]),
    (["limit", B, "--pages", "162", "--region", "60", "1000", "74", "990", "--column", "c", "--why", "edge-cut", "--what", "the leading digits",
      "--seen", "the last digits are cut"], "region", ["60", "1000", "74", "990"]),
    (["block", f"{B}/p1/text/b001", "--box", "60,140,960,900"], "box", [60.0, 140.0, 960.0, 900.0]),
])
def test_pages_and_boxes_take_spaces_commas_and_ranges(argv, dest, want):
    assert getattr(cli._parse(argv), dest) == want
    assert argforms.box_of(["60,1000", "74", "990"]) == [60.0, 1000.0, 74.0, 990.0]


def test_glyphs_takes_several_cells_and_runs_each(library, monkeypatch):      # noqa: F811
    a = cli._parse(["glyphs", "book/p1/t7/r001/maize", "r002/maize", "book/p1/t7/r003/rice"])
    seen = []
    real = cli.cmd_glyphs

    def one(ns):
        if isinstance(ns.where, list):
            return real(ns)
        seen.append(ns.where)
        return 0
    monkeypatch.setattr(cli, "cmd_glyphs", one)
    assert real(a) == 0
    assert seen == ["book/p1/t7/r001/maize", "book/p1/t7/r002/maize", "book/p1/t7/r003/rice"]


COLS = [{"id": "d_signation_des_marchandises", "name": "DÉSIGNATION DES MARCHANDISES"}, {"id": "unit_s", "name": "UNITÉS"},
        {"id": "pays_de_provenance", "name": "PAYS DE PROVENANCE"}, {"id": "moy_1867_1876", "name": "Moyenne décennale de 1867 à 1876"},
        {"id": "moy_1857_1866", "name": "Moyenne décennale de 1857 à 1866"}]


def test_a_column_by_its_exact_id_or_printed_name_only():
    assert argforms.column("unites", COLS) == "unit_s"                                   # the printed name, folded
    assert argforms.column("Pays de provenance", COLS) == "pays_de_provenance"
    assert argforms.column("d-signation des marchandises", COLS) == "d_signation_des_marchandises"   # the id, folded
    with pytest.raises(Exception, match="no column 'designation': did you mean d_signation_des_marchandises"):
        argforms.column("designation", COLS)                                            # a prefix is a candidate, never applied
    with pytest.raises(Exception, match="did you mean moy_1867_1876, moy_1857_1866"):
        argforms.column("moyenne", COLS)
    with pytest.raises(Exception, match="no column 'quantites' \\(columns"):
        argforms.column("quantites", COLS)


@pytest.mark.parametrize("token", ["t", "1", "d", "p", "tot"])
def test_a_word_prefix_never_names_a_column(token):          # the judge's probes (20261130T004330-judge-2b2e)
    cols = [{"id": "label", "name": "Designation"}, {"id": "1867", "name": "1867"}, {"id": "total", "name": "Total"},
            {"id": "pays", "name": "Pays"}]
    from diga import structure
    assert structure.resolve_column(token, cols) is None


def test_cNN_means_one_column_in_refs_and_in_structure(library):      # noqa: F811
    from diga import structure
    cols = [{"id": f"c{i:02d}", "name": ""} for i in range(1, 11)]
    assert structure.resolve_column("c1", cols) == "c01" and structure.resolve_column("c10", cols) == "c10"
    named = [{"id": "label", "name": ""}] + [{"id": f"c{i:02d}", "name": ""} for i in range(1, 4)]
    assert structure.resolve_column("c1", named) == "c01"          # --number-columns: label, c01, c02 …: c1 is c01, never the label
    a = cli._parse(["show", "book/p1/t7/r002/c2"])
    cli._named_columns(a)
    assert a.ref == "book/p1/t7/r002/maize"                        # no c02 id: the second column, as structure reads it


def test_a_cell_typed_with_a_printed_column_name_is_found(library, capsys):      # noqa: F811
    a = cli._parse(["show", "book/p1/t7/r002/Maize"])
    cli._named_columns(a)
    assert a.ref == "book/p1/t7/r002/maize"
    a = cli._parse(["fix", "book/p1/t7/r002/mai", "--to", "200", "--seen", "200", "--reason", "misread"])
    cli._named_columns(a)
    assert a.ref == "book/p1/t7/r002/mai"                          # a prefix is not applied, even on a command that writes
    capsys.readouterr()
    assert cli.main(["fix", "book/p1/t7/r002/mai", "--to", "200", "--seen", "200", "--reason", "misread"]) == 1
    assert "did you mean maize" in capsys.readouterr().err


# ---- 4. show --reading X --lines does the obvious thing ----

def test_show_a_reading_as_lines_and_csv(library, capsys):    # noqa: F811
    from diga.element import Element
    from diga.lib import Ref
    rid = next(e["reading"] for e in Element(Ref.parse("book/p1/t7")).events() if e["event"] == "reading")
    capsys.readouterr()
    assert cli.main(["show", "book/p1/t7", "--reading", rid, "--lines"]) == 0
    got = capsys.readouterr()
    assert "Batavia | 260 | 45 | 8" in got.out and "import with: dig-a import book/p1/t7 FILE --lines" in got.err
    assert cli.main(["show", "book/p1/t7", "--reading", rid, "--csv"]) == 0
    assert "row,region,maize,rice,cassava" in capsys.readouterr().out


# ---- 5. the usage sheet, generated from the parsers ----

def test_the_sheet_holds_each_command_with_what_its_parser_requires():
    text = needs.sheet(cli.parser(), "unit")
    lines = {l.split(":", 1)[0]: l for l in text.splitlines() if ":" in l and not l.startswith(" ")}
    for name in needs.UNIT:
        req = needs.required_line(_sub(name))[len("required: "):]
        assert lines[name] == f"{name}: {req}", name
    assert "rA..rB (also rA:rB" in text and "edge-cut" in text and "as printed|not an error" in text
    assert len(text) < 7000, len(text)
    sheet = {l.split(":", 1)[0]: l for l in text.splitlines()}
    assert "misprint kept" in sheet["confirm"] and "--why" in sheet["confirm"]      # what the judge found missing (2026-11-30)
    assert "--with" in sheet["fix"] and "--seen-with" in sheet["fix"]
    assert "--box" in sheet["pin"] and sheet["span"].startswith("span: CELL") and sheet["brace"].startswith("brace: ROW")


def test_a_unit_gets_the_sheet_in_its_brief(tmp_path):
    run = {"kind": "unit", "root": str(tmp_path), "slug": "book", "unit": "u1", "id": "r1", "model": "m", "dir": str(tmp_path), "by": "t"}
    (tmp_path / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
    assert "dig-a usage --for unit" in runner.system_text(run) and run["usage_sheet"] == "unit"
    for k, want in (("refresh", "refresh"), ("review", "review"), ("step", "step"), ("plan", "unit"), ("comments", "review")):
        r = {**run, "kind": k}
        assert f"dig-a usage --for {want}" in runner.system_text(r) and r["usage_sheet"] == want, k
    r_j = {**run, "kind": "judge"}
    assert "dig-a usage" not in runner.system_text(r_j) and r_j["usage_sheet"] is None
    cfg = {**runner.config(), "usage": {"sheet": ["unit", "comments"]}}
    assert "dig-a usage --for review" in runner.system_text({**run, "kind": "comments"}, cfg)
    assert "dig-a usage" not in runner.system_text(run, {**runner.config(), "usage": {"sheet": []}})


def test_harness_runs_time_splits_units_by_the_sheet():
    rows = [{"usage_sheet": "unit", "refused": {"a rule": 4}, "help": 1}, {"usage_sheet": None, "refused": {"a rule": 17}, "help": 12},
            {"usage_sheet": None, "refused": {"a rule": 15}, "help": 10}]
    got = timesplit.by_sheet(rows)
    assert got["with the usage sheet"] == {"units": 1, "refused": 4, "help": 1}
    assert got["without it"] == {"units": 2, "refused": 16, "help": 11}


def test_missing_refusals_of_a_check_still_count_toward_the_stop(tmp_path, monkeypatch):
    from diga import guide as G, slips
    monkeypatch.setattr(G, "_path", lambda: tmp_path / "guide.jsonl")
    for msg in ("missing: --why (R45, why the print is as it is: …); needed when the doubt has no reason code yet",
                "missing: --answers (e.g. --answers i004): dig-a adopt replaces what the reader read on b/p1/t: say what it answers"):
        assert G.on_refusal("decide", msg, "b/p1/t/r001/c") == ""
        assert "refused you 2 times" in G.on_refusal("decide", msg, "b/p1/t/r002/c")
    assert not G.NOT_A_CHECK.search("missing: --evidence (…)")
    assert slips.answered.__code__.co_consts      # the R115 gate is still a refusal of its own


# ---- 6. harness runs --time counts every refusal, not the calls that ended in error ----

def test_refusals_are_counted_from_every_line_and_the_guide_log(tmp_path):
    calls = [{"tool": "Bash", "text": "dig-a map-set: error: argument --add-pages: invalid int value: '162,163'\nok\n"
                                      "dig-a: --seen \"…\" in words: what the print shows there\n"
                                      "dig-a: none of the listed values fits? Do not pick the nearest one.\nlast command ok", "err": False},
             {"tool": "Bash", "text": "dig-a decide: error: unrecognized arguments: --reason x", "err": True}]
    got = timesplit.refusal_counts(calls)
    assert sum(got.values()) == 3 and got["flag it does not have"] == 1 and got["argument form"] == 2
    (tmp_path / "guide.jsonl").write_text("\n".join(json.dumps({"kind": "refusal", "msg": m}) for m in
                                                    ("missing: --why (…)", "missing: --seen (…)", "a rule", "x", "y")) + "\n")
    got = timesplit.refusal_counts(calls, str(tmp_path))
    assert sum(got.values()) == 5 and got["missing flag"] == 2
