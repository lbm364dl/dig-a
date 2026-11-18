"""`dig-a over SCRIPT`: each(el, st) over every element, in parallel; numbers summed per book."""
import json

from diga import cli, over
from test_runner import book  # noqa: F401  (fixture)


def test_each_runs_over_every_table_and_numbers_are_summed(book, tmp_path, capsys):
    s = tmp_path / "m.py"
    s.write_text("def each(el, st):\n    if el.ref.page == 2:\n        raise ValueError('no')\n    return {'rows': len(st['rows']), 'big': [r for r in st['rows']]}\n")
    res, info = over.run(str(s), workers=2)
    assert info["elements"] == 2 and dict(res)["book/p1/t7"]["rows"] == 2 and "ValueError" in dict(res)["book/p2/t8"]["error"]
    assert over.totals(res)["book"] == {"elements": 2, "rows": 2, "big": 2, "error": 1}
    assert cli.main(["over", str(s), "--workers", "1"]) == 0
    assert "2 elements" in capsys.readouterr().out
    assert json.loads((tmp_path / "m.results.jsonl").read_text().splitlines()[0])["ref"] == "book/p1/t7"


def test_slots_let_only_n_in_at_a_time(tmp_path, monkeypatch):
    import threading, time
    from diga import lib
    monkeypatch.setenv("DIGA_SLOTS", str(tmp_path))
    inside, peak = [0], [0]
    def work():
        with lib.slots("svc", 2, poll=0.01):
            inside[0] += 1; peak[0] = max(peak[0], inside[0]); time.sleep(0.05); inside[0] -= 1
    ts = [threading.Thread(target=work) for _ in range(7)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert peak[0] == 2
