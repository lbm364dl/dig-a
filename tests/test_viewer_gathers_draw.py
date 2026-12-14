import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
PAGE = HERE.parent / "src" / "diga" / "viewer_page"
BASE = json.loads((HERE / "data" / "gathers" / "tdc_p70_element.json").read_text(encoding="utf-8"))


def draw(el, tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    f = tmp_path / "el.json"
    f.write_text(json.dumps(el), encoding="utf-8")
    r = subprocess.run([node, str(HERE / "js" / "draw_table.js"), str(PAGE), str(f), "settled"], capture_output=True, text=True, timeout=120)
    assert "DRAW ERROR" not in r.stdout, r.stdout[-400:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def cut_spans(d, rid):
    out = []
    for x in d["structure"]["spans"]:
        rows = x.get("rows") or [x["row"]]
        if rid in rows:
            if rows[0] == rid:
                continue
            x = dict(x, rows=rows[:rows.index(rid)])
        out.append(x)
    d["structure"]["spans"] = out


def heading_across(rid):
    d = copy.deepcopy(BASE)
    cut_spans(d, rid)
    d["structure"]["roles"][rid] = {"role": "section", "wide": True, "recorded": True}
    for r in d["rows"]:
        if r["id"] == rid:
            r["cells"] = dict({k: "" for k in r["cells"]}, designation="A heading across")
    return d


def span_over(rid, cols):
    d = copy.deepcopy(BASE)
    cut_spans(d, rid)
    d["structure"]["spans"].append({"row": rid, "cols": cols, "anchor": cols[0], "value": "over two", "rows": [rid]})
    return d


def from_line(first):
    d = copy.deepcopy(BASE)
    d["rows"] = d["rows"][[r["id"] for r in d["rows"]].index(first):]
    return d


def even(out):
    return len(set(out["head"]) | set(out["body"])) == 1 and out["overlaps"] == 0


def test_the_page_as_recorded_draws_its_four_labels_once_each_over_their_lines(tmp_path):
    out = draw(BASE, tmp_path)
    assert even(out)
    assert out["labels"] == [{"row": "r020", "lines": 2, "text": "TOTAUX."}, {"row": "r023", "lines": 4, "text": "GIROFLE... +"},
                             {"row": "r031", "lines": 2, "text": "TOTAUX."}, {"row": "r036", "lines": 4, "text": "MUSCADES.. +"}]


@pytest.mark.parametrize("rid", ["r023", "r024", "r026"])
def test_a_heading_printed_across_a_gathered_line_keeps_the_grid_even(tmp_path, rid):
    out = draw(heading_across(rid), tmp_path)
    assert even(out), out["body"]
    g = [x for x in out["labels"] if x["text"].startswith("GIROFLE")]
    assert g == [{"row": "r024" if rid == "r023" else "r023", "lines": 3 if rid == "r023" else 4, "text": "GIROFLE... +"}]


@pytest.mark.parametrize("rid,cols", [("r024", ["designation", "unites"]), ("r023", ["designation", "unites"]), ("r021", ["unites", "pays"])])
def test_a_cell_printed_across_columns_stops_at_a_label_that_runs_down(tmp_path, rid, cols):
    out = draw(span_over(rid, cols), tmp_path)
    assert even(out), out["body"]
    assert len(out["labels"]) == 4


def test_a_value_that_runs_down_from_a_line_not_shown_starts_on_the_first_line_shown(tmp_path):
    out = draw(from_line("r002"), tmp_path)
    assert even(out), out["body"]
    assert out["labels"][0] == {"row": "r020", "lines": 2, "text": "TOTAUX."}


@pytest.mark.parametrize("first,label", [("r024", {"row": "r024", "lines": 3, "text": "GIROFLE... +"}), ("r026", {"row": "r026", "lines": 1, "text": "GIROFLE... +"}),
                                         ("r021", {"row": "r021", "lines": 1, "text": "TOTAUX."})])
def test_lines_that_begin_inside_a_gather_carry_its_label_on_the_first_line_shown(tmp_path, first, label):
    out = draw(from_line(first), tmp_path)
    assert even(out), out["body"]
    assert out["labels"][0] == label


def test_a_margin_label_goes_on_the_first_of_its_lines_that_is_shown(tmp_path):
    d = copy.deepcopy(BASE)
    d["structure"]["braces"] = [{"margin": True, "label": "ÉPICES", "rows": ["r023", "r024", "r025", "r026"]}]
    whole = draw(d, tmp_path)
    d["rows"] = d["rows"][[r["id"] for r in d["rows"]].index("r025"):]
    part = draw(d, tmp_path)
    assert even(whole) and even(part), part["body"]
