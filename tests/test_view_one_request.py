"""A picture in one request, and no picture larger than the agent is shown (tdc-fr-1867-1876-p1, wave 20261129T20: 42 of 206 requests a
unit only opened a picture `dig-a view` had just made; 156 of 453 pictures opened were over 2000 px and shrunk by Claude Code before the
model saw them, a 450-dpi strip seen at about 200 dpi, a contact sheet of 400-dpi cells at 0.39 of its size):
- `view --out PATH` writes the picture to PATH, first removing what is there, so a Read sent in the same message sees this view or no file;
  only in the run's folder (outside a run: a new file), never under the library's sources (14 824 evidence pictures there);
- the readers-first Read hook knows an --out picture by the crop it was made from;
- in a run, a view whose picture would pass [view] shown_px on its long side is rendered at the dpi that fits and says so, with the box that
  keeps the dpi asked; outside a run a person gets the dpi asked; the dpi rendered is logged;
- a contact sheet lays its cells out to stay whole on screen, and when they cannot, says it was shrunk and how many fit;
- in a run, a view without --out says once how to get the picture in one request, until the run uses --out;
- the unit's brief says it, and `harness runs --time` counts the pictures opened in the request that made them."""
import pytest
from PIL import Image

from diga import cli, guide as G, runner, timesplit as T, unithooks as U
from tests.test_diga import library  # noqa: F401  (the fixture)


@pytest.fixture
def inrun(library, monkeypatch):
    d = library / "library" / "runs" / "book" / "R1"
    d.mkdir(parents=True)
    (d / "run.json").write_text('{"id": "R1", "kind": "unit", "slug": "book", "unit": "t7", "dir": "%s"}' % d, encoding="utf-8")
    monkeypatch.setattr(G, "_path", lambda: d / "guide.jsonl")
    return d


def logged(d, kind):
    import json
    return [e for e in map(json.loads, (d / "guide.jsonl").read_text().splitlines()) if e["kind"] == kind]


def first_line(capsys):
    return capsys.readouterr().out.splitlines()


def test_out_writes_the_picture_where_the_agent_said(inrun, capsys):
    dst = inrun / "pics" / "v.png"
    assert cli.main(["view", "book/p1/t7/r001/maize", "--out", str(dst)]) == 0
    out = first_line(capsys)
    assert out[0] == str(dst) and Image.open(dst).size[0] > 0
    assert cli.main(["view", "book/p1", "--box", "0", "0", "500", "200", "--dpi", "100", "--out", str(dst)]) == 0
    assert first_line(capsys)[0] == str(dst) and Image.open(dst).size == (414, 234)


def test_a_view_that_fails_leaves_no_old_picture_at_out(inrun, capsys):
    dst = inrun / "v.png"
    dst.write_bytes(b"an older picture")
    assert cli.main(["view", "book/p9", "--out", str(dst)]) != 0
    assert not dst.exists()


def test_out_names_a_png(inrun, capsys):
    assert cli.main(["view", "book/p1", "--out", str(inrun / "v.txt")]) != 0
    assert ".png" in capsys.readouterr().err


def test_out_writes_only_in_the_run_folder_and_never_over_the_record(inrun, library, capsys):
    outside = library / "elsewhere.png"
    outside.write_bytes(b"kept")
    evidence = library / "library" / "sources" / "book" / "pages" / "0001" / "t7" / "evidence" / "e.png"
    evidence.parent.mkdir(parents=True)
    evidence.write_bytes(b"kept")
    (inrun / "link.png").symlink_to(outside)
    up = inrun / ".." / ".." / ".."
    for p in (outside, evidence, inrun / "link.png", up / "sources" / "book" / "pages" / "0001" / "t7" / "evidence" / "e.png",
              inrun / ".." / "R2" / "x.png"):
        assert cli.main(["view", "book/p1", "--dpi", "50", "--out", str(p)]) != 0
        assert "--out" in capsys.readouterr().err
    assert outside.read_bytes() == evidence.read_bytes() == b"kept" and (inrun / "link.png").is_symlink()


def test_outside_a_run_out_writes_a_new_file_only_and_never_under_sources(library, capsys):
    new = library / "new.png"
    assert cli.main(["view", "book/p1", "--dpi", "50", "--out", str(new)]) == 0 and new.exists()
    assert cli.main(["view", "book/p1", "--dpi", "50", "--out", str(new)]) != 0
    assert "replaces nothing" in capsys.readouterr().err
    assert cli.main(["view", "book/p1", "--dpi", "50", "--out", str(library / "library" / "sources" / "book" / "x.png")]) != 0
    assert "sources" in capsys.readouterr().err


def test_the_readers_first_hook_knows_an_out_picture_by_its_crop(inrun, capsys):
    call = lambda path: U.looks({"tool_name": "Read", "tool_input": {"file_path": path}, "cwd": str(inrun)}, U.Context(inrun))
    assert cli.main(["view", "book/p1", "--box", "0", "0", "500", "200", "--dpi", "100"]) == 0
    crop = capsys.readouterr().out.splitlines()[0]
    assert "no reader was asked" in call(crop)
    assert cli.main(["view", "book/p1", "--box", "0", "0", "500", "200", "--dpi", "100", "--out", str(inrun / "look1.png")]) == 0
    assert "no reader was asked" in call(str(inrun / "look1.png"))
    assert "box 0 0 500 200" in call(str(inrun / "look1.png"))
    with (inrun / "guide.jsonl").open("a") as fh:
        fh.write('{"kind": "crossread", "ref": "book/p1", "box": [0, 0, 500, 200]}\n')
    assert call(str(inrun / "look1.png")) is None


def test_the_dpi_rendered_is_logged_with_the_picture(inrun, capsys):
    assert cli.main(["view", "book/p1", "--dpi", "600", "--out", str(inrun / "a.png")]) == 0
    e = logged(inrun, "picture")[-1]
    assert (e["dpi"], e["asked"], e["out"]) == (170, 600, str(inrun / "a.png")) and e["path"].endswith("p0001@170.png")
    cells = ["book/p1/t7/r001/maize", "r002/maize", "r003/maize", "r001/rice", "r002/rice", "r003/rice"] * 3
    assert cli.main(["view", *cells, "--dpi", "900", "--cols", "1"]) == 0
    e = logged(inrun, "picture")[-1]
    assert e["asked"] == 900 and e["dpi"] < 900 and e["cells"][0] == cells[0]


def test_the_cap_is_a_setting_and_only_for_agents_in_a_run(library, capsys, monkeypatch):
    assert runner.config()["view"]["shown_px"] == 2000 and "2026-11-29" in runner.config()["view"]["shown_px_measured"]
    assert cli.main(["view", "book/p1", "--dpi", "600"]) == 0
    out = first_line(capsys)
    assert "@600" in out[0] and "rendered at" not in "\n".join(out)
    monkeypatch.setattr(G, "_path", lambda: library / "r" / "guide.jsonl")
    cfg = runner.config()
    monkeypatch.setattr(runner, "config", lambda: {**cfg, "view": {"shown_px": 2576}})
    assert cli.main(["view", "book/p1", "--dpi", "600"]) == 0
    assert "@220" in first_line(capsys)[0]


def test_a_picture_over_what_is_shown_is_rendered_at_the_dpi_that_fits(inrun, capsys):
    assert cli.main(["view", "book/p1", "--dpi", "600"]) == 0
    out = first_line(capsys)
    w, h = Image.open(out[0]).size
    assert max(w, h) <= 2000 and "@170" in out[0]
    said = "\n".join(out)
    assert "rendered at 170 dpi, not 600" in said and "4958x7017 px" in said and "a box at most 285 permille tall" in said
    assert cli.main(["view", "book/p1", "--box", "0", "0", "400", "280", "--dpi", "600"]) == 0
    out = first_line(capsys)
    assert "@600" in out[0] and "rendered at" not in "\n".join(out)
    assert cli.main(["view", "book/p1", "--box", "0", "0", "1000", "100", "--dpi", "900"]) == 0
    assert "a box at most 268 permille wide" in "\n".join(first_line(capsys))


def test_a_contact_sheet_lays_its_cells_out_to_stay_whole_on_screen():
    assert cli._sheet_cols(26, 420, 240) == 4             # two a row made 860x3250 px, shown at 0.61 (tdc wave 20261129T20)
    assert cli._sheet_cols(6, 420, 130) == 1 and cli._sheet_cols(26, 420, 240, cols=2) == 2
    assert cli._sheet_cols(60, 420, 240) == 6             # too many to fit whole: the layout shrunk least


def test_a_contact_sheet_says_when_it_cannot_stay_whole(inrun, capsys):
    cells = ["book/p1/t7/r001/maize", "r002/maize", "r003/maize", "r001/rice", "r002/rice", "r003/rice"] * 3
    assert cli.main(["view", *cells, "--dpi", "900", "--cols", "1"]) == 0
    out = first_line(capsys)
    assert max(Image.open(out[0]).size) <= 2000
    said = "\n".join(out)
    assert "shrunk to" in said and "of these cells fit one picture at 900 dpi" in said


def test_a_contact_sheet_labels_its_cells_without_what_they_share(library, capsys, monkeypatch):
    import PIL.ImageDraw as D
    seen, orig = [], D.ImageDraw.text
    monkeypatch.setattr(D.ImageDraw, "text", lambda self, xy, text, *a, **k: (seen.append(text), orig(self, xy, text, *a, **k))[1])
    assert cli.main(["view", "book/p1/t7/r001/maize", "r002/rice"]) == 0
    assert seen[0].startswith("1. r001/maize  stored '120'") and seen[1].startswith("2. r002/rice")
    out = capsys.readouterr().out
    assert "1. book/p1/t7/r001/maize  stored '120'" in out


def test_in_a_run_a_view_without_out_says_once_how_to_get_it_in_one_request(library, capsys, tmp_path, monkeypatch):
    log = tmp_path / "run" / "guide.jsonl"
    monkeypatch.setattr(G, "_path", lambda: log)
    assert cli.main(["view", "book/p1", "--dpi", "50"]) == 0
    assert "--out PATH" in capsys.readouterr().out
    assert cli.main(["view", "book/p1", "--dpi", "50", "--out", str(tmp_path / "run" / "a.png")]) == 0
    assert "--out PATH" not in capsys.readouterr().out
    assert cli.main(["view", "book/p1", "--dpi", "50"]) == 0
    assert "--out PATH" not in capsys.readouterr().out
    monkeypatch.setattr(G, "_path", lambda: None)
    assert G.out_hint(False) == ""


def test_the_unit_brief_says_it():
    assert "`dig-a view … --out PATH`" in runner.READERS_FIRST and "same message, the Bash call first" in runner.READERS_FIRST


def test_harness_time_counts_pictures_opened_where_they_were_made():
    def call(tool, inp, mid, n):
        return {"tool": tool, "t0": n, "dt": 1.0, "wall": 1.0, "msg": mid, "in_chars": 1, "imgs": int(tool == "Read"), "err": False,
                "text": "", "id": f"c{n}", "parts": T.parts_of(tool, inp)}
    view = {"command": ".venv/bin/dig-a view b/p1 --out /r/a.png"}
    pic = {"file_path": "/r/a.png"}
    calls = [call("Bash", view, "m1", 0), call("Read", pic, "m1", 1),
             call("Read", pic, "m2", 2), call("Bash", view, "m2", 3),
             call("Bash", view, "m3", 4), call("Read", pic, "m4", 5)]
    msgs = {m: {"calls": [c["id"] for c in calls if c["msg"] == m], "usage": {}, "model": None} for m in ("m1", "m2", "m3", "m4")}
    raw = {"run": {"id": "x", "exit": 0}, "id": "x", "msgs": msgs, "result": {}}
    m = {"calls": calls, "total": 6.0, "model": 0.0, "thinking": 0.0, "nothing": 0.0}
    s = T.summarise(raw, m, {}, {})
    assert (s["opened_where_made"], s["only_pictures"]) == (1, 1)


def test_harness_time_reports_the_largest_picture_an_agent_received():
    import base64
    import io
    buf = io.BytesIO()
    Image.new("RGB", (37, 2000)).save(buf, "PNG")
    img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(buf.getvalue()).decode()}}
    assert T._text([{"type": "text", "text": "x"}, img]) == ("x", 1, 2000)
    calls = [{"tool": "Read", "t0": 0, "dt": 1.0, "wall": 1.0, "msg": "m", "in_chars": 1, "imgs": 1, "edge": e, "err": False, "text": "",
              "id": f"c{e}", "parts": T.parts_of("Read", {"file_path": "/r/a.png"})} for e in (1200, 2576)]
    raw = {"run": {"id": "x", "exit": 0}, "id": "x", "msgs": {"m": {"calls": ["c1200", "c2576"], "usage": {}, "model": None}}, "result": {}}
    s = T.summarise(raw, {"calls": calls, "total": 2.0, "model": 0.0, "thinking": 0.0, "nothing": 0.0}, {}, {})
    assert s["largest_picture"] == 2576
