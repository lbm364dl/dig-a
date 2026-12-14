"""R121: dig-a says the rules at the moment they apply. Cases from the audit of 31 unit runs (2026-11-23): boxes claimed reviewed with
the picture thrown away (172 elements), one --seen pasted over many doubts, a check refused and worked around, a closed list with no
way out (pdf 327 left: 'misplaced-column' filed for what the agent itself called centred quantities and missing units lines)."""
import pytest

from diga import guide as G, lib
from tests.test_diga import library  # noqa: F401  (the fixture)


@pytest.fixture
def run_log(tmp_path, monkeypatch):
    p = tmp_path / "run" / "guide.jsonl"
    monkeypatch.setattr(G, "_path", lambda: p)
    return p


def test_outside_a_run_nothing_is_kept_or_said(monkeypatch):
    monkeypatch.setattr(G, "_path", lambda: None)
    assert G.on_refusal("adopt", "refused: x") == ""
    assert G.check_seen("confirm", "b/p1/t/r001/c", "1 + 2 = 3") == []
    G.check_reviewed("b/p1/t")            # no run: no claim to check


def test_the_same_check_refusing_twice_says_stop_and_flag(run_log):
    assert G.on_refusal("adopt", "adopt refused: i012 names no diagnosis for r003") == ""
    msg = G.on_refusal("adopt", "adopt refused: i019 names no diagnosis for r044")       # the same check, other ids
    assert "refused you 2 times" in msg and "dig-a flag" in msg and "gamed" in msg
    assert G.on_refusal("import", "import refused: something else") == ""                 # another check counts on its own


def test_only_tries_at_the_same_check_on_the_same_table_count(run_log):
    """fao-crops-1953 c010, TDC c022: 'refused 4 times' came before the first refusal was read: the same check in a loop over four
    pages, reads started side by side, a reference written wrongly, a query that found nothing."""
    msg = "--kind labels over 30 lines (r002-r031) shown on 1 crop"
    assert G.on_refusal("diagnose", msg, "b/p40/table/r002") == ""
    assert G.on_refusal("diagnose", msg, "b/p41/table/r002") == ""                       # another table: not a retry
    assert "refused you 2 times in this run on b/p41/table" in G.on_refusal("diagnose", msg, "b/p41/table/r007")
    for m in ("b/p40/table has been read already (first reading by x)", "bad reference 'p40': expected slug/p<pdf page>/...",
              "the PaddleOCR worker died at pdf 40"):
        assert G.on_refusal("read", m, "b/p40/table") == "" and G.on_refusal("read", m, "b/p40/table") == ""
    assert G.on_refusal("show", "nothing has been read at b/p40/x yet", "b/p40/x", counts=False) == ""
    assert G.on_refusal("show", "nothing has been read at b/p40/x yet", "b/p40/x", counts=False) == ""
    assert not [e for e in G.entries("refused") if e["cmd"] in ("read", "show")]



def test_a_slip_in_the_call_is_no_retry_of_a_check(run_log):
    # tdc-fr-1867-1876-p1 c069: a confirm on a doubt a fix had closed, a wrong row id, a flag left out counted as tries of a check
    for cmd, m in (("confirm", "no open issue on b/p94/t/r003/c1867. To record that this figure, which has no doubt, …"),
                   ("show", "--rows r090-r099: no line r099 (lines r001…r040)"), ("fix", "b/p94/t/r099/c1: no such row"),
                   ("fix", "--reason is required: why the cell changes"), ("move", "say what moves: --rows rA..rB --from-col X …"),
                   ("span", "--cols: b/p94/t has no column c9")):
        assert G.on_refusal(cmd, m, "b/p94/t") == "" and G.on_refusal(cmd, m, "b/p94/t") == ""
    assert not G.entries("refused")


def test_seen_holding_arithmetic_or_a_reader_gets_a_hint(run_log):
    h = G.check_seen("fix", "b/p1/t/r001/c", "6.777 + 600 + 100 printed, total 7.476 printed (sum 7.477)")
    assert h and "--relation" in h[0]
    assert G.check_seen("fix", "b/p1/t/r002/c", "1.083") == []
    # fao-crops-1953 c009: an asterisk printed against a figure is a mark, not a multiplication; spaced alike on both sides it is one
    assert G.check_seen("fix", "b/p1/t/r003/c", "8 *201") == [] and G.check_seen("fix", "b/p1/t/r004/c", "8* 201") == []
    assert G.check_seen("fix", "b/p1/t/r005/c", "8 * 201") and G.check_seen("fix", "b/p1/t/r006/c", "8*201")
    # tdc-fr-1867-1876-p1 refresh 20261202T173900: `applies` says what the page lays out for a table, a sum among it, never a cell's print
    said = "Totaux/Total des valeurs/Droits printed after each good's lines sum its lines"
    assert [G.check_seen("applies", f"b/p{p}/t", f"{said} (page {p})") for p in (162, 163, 164)] == [[], [], []]
    assert G.check_seen("brace", "b/p1/t/r001", "the total of the block under its brace") == []
    assert [e["ref"] for e in G.entries("seen")][-4:] == ["b/p162/t", "b/p163/t", "b/p164/t", "b/p1/t/r001"]
    # a paste over tables or rows is still said
    h = [G.check_seen("applies", f"b/p{p}/t", said) for p in (165, 166, 167)]
    assert h[:2] == [[], []] and len(h[2]) == 1 and "the same --seen" in h[2][0]


def test_boxes_reviewed_need_a_picture_made_by_an_earlier_command(run_log, monkeypatch):
    with pytest.raises(lib.DigaError, match="no picture"):
        G.check_reviewed("b/p1/t1")
    monkeypatch.setattr(G, "_shell", lambda: 101)
    G.log("view", ref="b/p1/t1", element="b/p1/t1", cells=True)
    with pytest.raises(lib.DigaError, match="same command"):         # `view …; pin --reviewed` in one shell: never opened
        G.check_reviewed("b/p1/t1")
    monkeypatch.setattr(G, "_shell", lambda: 102)                       # a later tool call, however soon (XII-1-b: 4 s)
    G.check_reviewed("b/p1/t1")


def test_a_picture_before_any_reader_says_readers_first(run_log):
    assert "readers first" in G.read_first_hint("b/p7", whole=True)
    G.log("crossread", ref="b/p7/t/r001/c", cell="b/p7/t/r001/c")
    assert G.read_first_hint("b/p7", whole=True) == ""
    assert G.read_first_hint("b/p8/t/r001/c", whole=False) == ""


def test_a_kind_the_list_lacks_is_proposed_as_name_and_meaning():
    p = G.proposal("structure: figures printed across two columns, a units line missing", "diagnosis kind")
    assert p == {"name": "structure", "means": "figures printed across two columns, a units line missing", "list": "diagnosis kind"}
    with pytest.raises(lib.DigaError, match="name: what it means"):
        G.proposal("structure", "diagnosis kind")


def test_lessons_written_before_r111_are_served_with_the_rule_that_replaced_them():
    from diga import cli
    assert "superseded" in cli._superseded("  trial  pdf 67-68: tables typed directly from 230 dpi band crops")
    assert "superseded" in cli._superseded("  brief  first exp reading had slid labels; transcribed from 260 dpi crops")
    assert cli._superseded("  brief  Sums: add that column up against its total lines") == ""


def test_lessons_that_already_say_the_rule_or_use_typed_otherwise_are_not_tagged():
    from diga import cli
    for line in ("  brief  keep settled work, do not reread or retype cells to tidy them",
                 "  brief  Pages left by an agent who gave a unit back are DRAFTS: never retype what the readers read",
                 "  brief  a two-panel table typed as ONE element",
                 "  brief  region-typed tables keep their box"):
        assert cli._superseded(line) == "", line


def test_the_same_seen_on_many_cells_is_a_hint_not_a_refusal(run_log):
    for r in ("r001", "r002", "r003"):
        h = G.check_seen("confirm", f"b/p1/t/{r}/unit", "Qˡ mét.")       # the unit printed on every line: true repeats
    assert h and "really repeats" in h[0]


def test_a_picture_of_the_page_with_its_cells_counts_for_its_elements(run_log, monkeypatch):
    monkeypatch.setattr(G, "_shell", lambda: 201)
    G.log("view", ref="b/p1", element=None, cells=True)
    monkeypatch.setattr(G, "_shell", lambda: 202)
    G.check_reviewed("b/p1/t1")
    G.check_reviewed("b/p1/t2")            # no burst rule: each element's claim stands on the picture


def test_the_bands_step_is_said_once_a_run(library, run_log, monkeypatch):
    """dev-334-335 (2026-11-23): '[next] dig-a reread … --bands 12' came after every command, on tables already settled."""
    monkeypatch.setattr(G, "_new_here", lambda el: True)
    first, second = G.next_line("book/p1/t7"), G.next_line("book/p1/t7")
    assert "--bands" in first and "--bands" not in second


def test_an_argument_in_the_wrong_form_is_no_try_at_a_check(run_log):
    """TDC imp-134-137 and imp-138-141 (2026-11-29): the stop notice came after a mistyped --why/--evidence code and a --seen too short
    for a limit: the refusal lists what fits, and writing it right is no second try at a check of the page."""
    from diga import reasons
    import pytest
    from diga.lib import DigaError
    with pytest.raises(DigaError) as e:
        reasons.parse("evidence", "not-a-code-at-all")
    for m in (str(e.value), '--seen "…" in words: what the print shows there',
              "--why says what took it from the scan: one of cut, faint"):
        assert G.on_refusal("confirm", m, "b/p40/table/r002/c") == "" and G.on_refusal("confirm", m, "b/p40/table/r002/c") == ""
    assert not [e for e in G.entries("refused") if e["cmd"] == "confirm"]


def test_a_hand_in_refused_twice_by_the_books_own_check_asks_for_a_misfit_claim_not_a_person(run_log):
    """tdc-fr-1867-1876-p1 imp-200-203 (wave 20261130T014): refused by check_tdc.py alone on a held '-' mean, the unit cleared the holds
    to please the check, then restored them; the stop told it to hand the place to a person."""
    m = ("imp-200-203 not accepted:\n  check failed: .venv/bin/python library/sources/tdc-fr-1867-1876-p1/check_tdc.py 200 201 202 203:  A|B. "
         "Failing:\n    FAIL  p201/table/r031/moy_1867_1876 printed mean - (held for r027..r031, taken over r032):")
    assert G.on_refusal("harness", m) == ""
    msg = G.on_refusal("harness", m)
    assert "dig-a misfit" in msg and "no person" in msg and "dig-a flag" not in msg
