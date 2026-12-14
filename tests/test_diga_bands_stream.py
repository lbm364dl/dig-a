"""Non-torch unit tests for `diga.bands` and `diga.stream` with local neural readers (`diga-suite:4bit`, `diga-vlm:4bit`)."""
from __future__ import annotations

import json
import subprocess

import pymupdf
import pytest

from diga import bands, cli, lib, readers, relay, stream
from diga.element import Element, table

ROWS = [
    (name, str(100 + 7 * i), str(500 + 11 * i))
    for i, name in enumerate(
        [
            "Alderney",
            "Bantam",
            "Cheribon",
            "Djokja",
            "Elmina",
            "Fernando",
            "Guernsey",
            "Hobart",
            "Ivrea",
            "Jaffna",
            "Kandy",
            "Lombok",
        ]
    )
]


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "tester")
    doc = pymupdf.open()
    for _ in range(6):
        pg = doc.new_page()
        for i, (lab, a, b) in enumerate(ROWS):
            pg.insert_text((72, 120 + 20 * i), lab)
            pg.insert_text((300, 120 + 20 * i), a)
            pg.insert_text((400, 120 + 20 * i), b)
    pdf_path = tmp_path / "sample.pdf"
    doc.save(pdf_path)
    doc.close()
    assert cli.main(["add", str(pdf_path), "--slug", "book", "--from", "test"]) == 0
    return "book"


def _rows_in_box(box):
    return [r for i, r in enumerate(ROWS) if box[1] <= (120 + 20 * i - 4) / 842 * 1000 <= box[3]]


def test_stream_load_defaults_to_diga_suite_when_default_reader_is_local(book, monkeypatch):
    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")
    method_dir = lib.source_dir(book) / "method"
    method_dir.mkdir(exist_ok=True)
    (method_dir / "read.toml").write_text(
        '[[read]]\npages = "1-2"\nas = "t1"\n\n'
        '[[read]]\npages = "3"\nas = "notes"\nkind = "text"\n\n'
        '[[read]]\npages = "1"\nas = "t1"\nreader = "diga-vlm:4bit"\n',
        encoding="utf-8",
    )

    entries = stream.load(book)
    assert [(e["as"], e["kind"], e["reader"]) for e in entries] == [
        ("t1", "table", "diga-suite:4bit"),
        ("notes", "text", "diga-suite:4bit"),
        ("t1", "table", "diga-vlm:4bit"),
    ]


def test_stream_have_matches_diga_suite_and_diga_vlm_variants_accurately(book):
    el = Element(lib.Ref(book, 1, "t1"))
    cols, rows_a = table(["label", "a", "b"], [["Alderney", "100", "500"]])
    _, rows_b = table(["label", "a", "b"], [["Alderney", "100", "501"]])
    _, rows_c = table(["label", "a", "b"], [["Alderney", "100", "502"]])

    rd_4bit = el.add_reading("table", cols, rows_a, {"reader": "diga-suite:4bit", "model": "diga-suite:4bit-v1"}, "tester")
    el.add_reading("table", cols, rows_b, {"reader": "diga-suite", "model": "diga-suite-v1"}, "tester")
    el.add_reading("table", cols, rows_c, {"reader": "diga-vlm:4bit", "model": "diga-vlm:4bit-v1"}, "tester")

    # diga-suite:4bit and diga-suite count as the same reader family, distinct from diga-vlm and vlm
    assert stream.have(book, 1, "t1", "diga-suite:4bit") == 2
    assert stream.have(book, 1, "t1", "diga-suite") == 2
    assert stream.have(book, 1, "t1", "diga-vlm:4bit") == 1
    assert stream.have(book, 1, "t1", "diga-vlm") == 1
    assert stream.have(book, 1, "t1", "vlm") == 0
    assert stream.have(book, 1, "t1", "vlm:gemini") == 0

    # Retiring one diga-suite:4bit reading decrements the count to 1
    el._append("retire_reading", "tester", reading=rd_4bit["id"], reason="superseded")
    assert stream.have(book, 1, "t1", "diga-suite:4bit") == 1

    # todo reflects accurate remaining need
    entries = [
        {"pages": [1], "as": "t1", "hint": None, "reader": "diga-suite:4bit", "times": 2, "kind": "table", "box": None, "role": None, "doubts": False, "order": 0},
        {"pages": [1], "as": "t1", "hint": None, "reader": "diga-vlm:4bit", "times": 1, "kind": "table", "box": None, "role": None, "doubts": False, "order": 1},
    ]
    tasks = stream.todo(book, entries)
    assert [(t["reader"], t["have"], t["need"]) for t in tasks] == [
        ("diga-suite:4bit", 1, 1),
        ("diga-vlm:4bit", 1, 0),
    ]


def test_stream_run_caps_local_diga_concurrency_to_four_unless_overridden(book, monkeypatch):
    monkeypatch.delenv("DIGA_LOCAL_STREAM_PARALLEL", raising=False)
    method_dir = lib.source_dir(book) / "method"
    method_dir.mkdir(exist_ok=True)
    (method_dir / "read.toml").write_text(
        '[[read]]\npages = "1-6"\nas = "t1"\nreader = "diga-suite:4bit"\n',
        encoding="utf-8",
    )
    entries = stream.load(book)

    seen_workers: list[int] = []
    real_tpe = stream.cf.ThreadPoolExecutor

    def spy_tpe(*args, **kwargs):
        mw = kwargs.get("max_workers") if "max_workers" in kwargs else args[0]
        seen_workers.append(mw)
        return real_tpe(*args, **kwargs)

    monkeypatch.setattr(stream.cf, "ThreadPoolExecutor", spy_tpe)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda argv, **kw: subprocess.CompletedProcess(argv, 0, stdout="", stderr=""),
    )

    # Default parallel=6 and high parallel=16 cap to 4 for all-local diga-* tasks
    res = stream.run(book, entries, parallel=6, say=lambda _m: None)
    assert res["done"] == 6 and res["failed"] == 0
    stream.run(book, entries, parallel=16, say=lambda _m: None)
    # Explicit parallel below 4 is preserved
    stream.run(book, entries, parallel=2, say=lambda _m: None)
    # Explicit env override raises or removes cap
    monkeypatch.setenv("DIGA_LOCAL_STREAM_PARALLEL", "8")
    stream.run(book, entries, parallel=16, say=lambda _m: None)
    monkeypatch.setenv("DIGA_LOCAL_STREAM_PARALLEL", "off")
    stream.run(book, entries, parallel=16, say=lambda _m: None)
    monkeypatch.delenv("DIGA_LOCAL_STREAM_PARALLEL", raising=False)
    # Explicit parameter override
    stream.run(book, entries, parallel=16, say=lambda _m: None, max_local_parallel=3)
    assert seen_workers == [4, 4, 2, 8, 16, 3]

    # Non-local (or mixed) streams are not capped to 4
    seen_workers.clear()
    (method_dir / "read.toml").write_text(
        '[[read]]\npages = "1-6"\nas = "t1"\nreader = "vlm"\n',
        encoding="utf-8",
    )
    stream.run(book, stream.load(book), parallel=10, say=lambda _m: None)
    assert seen_workers == [10]


@pytest.mark.relay_check
def test_cli_stream_runs_offline_for_diga_suite_without_csic_relay(book, monkeypatch):
    method_dir = lib.source_dir(book) / "method"
    method_dir.mkdir(exist_ok=True)
    (method_dir / "read.toml").write_text(
        '[[read]]\npages = "1"\nas = "t1"\nreader = "diga-suite:4bit"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(relay, "live", lambda timeout=3.0: None)
    called_sub: list[list[str]] = []
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda argv, **kw: called_sub.append(argv) or subprocess.CompletedProcess(argv, 0, stdout="", stderr=""),
    )

    assert cli.main(["stream", book]) == 0
    assert len(called_sub) == 1
    assert "--reader" in called_sub[0] and "diga-suite:4bit" in called_sub[0]


def test_bands_read_with_diga_suite_stitches_cleans_method_and_sums_timings(book, monkeypatch):
    calls: list[dict] = []
    strip_durations = [1.234, 2.345, 0.911, 1.111]

    def fake_read(reader, slug, page, kind, box, hint=None, rotate=0, head=None, **extra):
        idx = len(calls)
        calls.append({"reader": reader, "box": box, "hint": hint, "head": head, "extra": dict(extra)})
        lines = _rows_in_box(box)
        cols, rows = table(["Pays", "ColA", "ColB"], [list(t) for t in lines])
        # Simulate rich strip-local diga-suite metadata that must NOT leak from the last strip onto stitched top rows
        for r in rows:
            r["cell_boxes"] = {"pays": [50.0, 100.0, 200.0, 120.0]}
        method = {
            "reader": reader,
            "family": "diga-multi-family",
            "model": f"{reader}-v1",
            "dpi": 200,
            "box": box,
            "restored": True,
            "boxes_reliable": True,
            "confidence": {"r001/cola": 0.99},
            "verified_by": {"r001/cola": "both_families_agree"},
            "disagreements": [{"row": 0, "row_id": "r001", "col_id": "cola", "vlm": "1", "cell": "2"}],
            "n_disagreements": 1,
            "roles": {"r001": "data"},
            "head_texts": ["Pays", "ColA", "ColB"],
            "timings": {"total_s": strip_durations[idx], "vlm_s": 0.8},
        }
        return cols, rows, method, f"ok strip {idx + 1}"

    monkeypatch.setattr(readers, "read", fake_read)
    cols, rows, method, note = bands.read("diga-suite:4bit", book, 1, [0, 100, 1000, 460], ["label", "a", "b"], n=5, overlap=2)

    assert len(calls) >= 3
    # Never passes VLM-only kwargs to custom diga-* readers
    assert all(c["extra"] == {} for c in calls)
    # Never injects JSON-schema 'as "columns"' wording into custom GFT reader hints
    assert all('as "columns"' not in (c["hint"] or "") for c in calls)
    assert all("label | a | b" in (c["hint"] or "") for c in calls)
    assert calls[0]["head"] is None and all(c["head"] is not None for c in calls[1:])

    # Stitched rows and aligned column IDs match all 12 printed rows in order
    assert [c["id"] for c in cols] == ["label", "a", "b"]
    assert [r["cells"]["label"] for r in rows] == [r[0] for r in ROWS]
    assert [r["cells"]["a"] for r in rows] == [r[1] for r in ROWS]
    assert [r["cells"]["b"] for r in rows] == [r[2] for r in ROWS]

    # Preserves reader identity and sums per-strip timings["total_s"]
    assert method["reader"] == "diga-suite:4bit"
    assert method["family"] == "diga-multi-family"
    assert method["model"] == "diga-suite:4bit-v1"
    expected_total = round(sum(strip_durations[: len(calls)]), 3)
    assert method["timings"] == {"total_s": expected_total}
    assert method["usage"] == {"input_tokens": 0, "output_tokens": 0}
    assert len(method["bands"]["strips"]) == len(calls)
    assert note and "strip 1: ok strip 1" in note

    # Strip-local evidence MUST NOT leak onto the stitched table
    for forbidden in ("confidence", "verified_by", "disagreements", "n_disagreements", "roles", "head_texts", "boxes_reliable", "box"):
        assert forbidden not in method


def test_bands_read_keeps_json_schema_hint_for_vlm():
    vlm_hint = bands._hint(["label", "a", "b"], 1, 2, True, None, head=False, json_schema=True)
    custom_hint = bands._hint(["label", "a", "b"], 1, 2, True, None, head=False, json_schema=False)
    assert 'as "columns"' in vlm_hint
    assert 'as "columns"' not in custom_hint


def test_bands_read_handles_empty_strip_and_diga_error_for_diga_vlm(book, monkeypatch):
    seen = []

    def flaky_read(reader, slug, page, kind, box, hint=None, rotate=0, head=None, **extra):
        idx = len(seen)
        seen.append(box)
        if idx == 0:
            # First strip returns empty (no rows, no columns) instead of raising
            return [], [], {"reader": reader, "family": "diga-vlm", "model": "diga-vlm:4bit-v1", "timings": {"total_s": 0.5}}, None
        if idx == 1:
            raise lib.DigaError("transient worker hiccup")
        lines = _rows_in_box(box)
        cols, rows = table(["label", "a", "b"], [list(t) for t in lines])
        return cols, rows, {"reader": reader, "family": "diga-vlm", "model": "diga-vlm:4bit-v1", "timings": {"total_s": 1.2}}, None

    monkeypatch.setattr(readers, "read", flaky_read)
    cols, rows, method, _ = bands.read("diga-vlm:4bit", book, 1, [0, 100, 1000, 460], None, n=5, overlap=2)

    assert [c["id"] for c in cols] == ["label", "a", "b"]
    assert rows
    assert method["reader"] == "diga-vlm:4bit"
    assert method["timings"] == {"total_s": 1.7}
    failed = [m for m in method["bands"]["asked"] if m.get("failed")]
    assert len(failed) == 2
    assert "no rows" in failed[0]["failed"]
    assert "transient worker hiccup" in failed[1]["failed"]

    # If every strip returns empty, bands.read raises lib.DigaError cleanly
    monkeypatch.setattr(
        readers,
        "read",
        lambda *a, **k: ([], [], {"reader": "diga-vlm:4bit"}, None),
    )
    with pytest.raises(lib.DigaError, match="no strip could be read"):
        bands.read("diga-vlm:4bit", book, 1, [0, 100, 1000, 460], ["label", "a", "b"], n=5, overlap=2)


def test_cli_reread_bands_with_diga_models_as_primary_and_second(book, tmp_path, monkeypatch, capsys):
    csv_path = tmp_path / "t1.csv"
    csv_path.write_text("label,a,b\n" + "\n".join(",".join(r) for r in ROWS) + "\n", encoding="utf-8")
    assert cli.main(["import", f"{book}/p1/t1", str(csv_path), "--method", "test import"]) == 0

    called_readers: list[str] = []

    def strip_reader(reader, slug, page, kind, box, hint=None, rotate=0, head=None, **extra):
        called_readers.append(reader)
        lines = _rows_in_box(box)
        if reader == "diga-vlm:4bit":
            lines = [(lab, "999" if lab == "Hobart" else a, b) for lab, a, b in lines]
        cols, rows = table(["label", "a", "b"], [list(t) for t in lines])
        return cols, rows, {"reader": reader, "model": f"{reader}-v1", "timings": {"total_s": 0.4}}, None

    monkeypatch.setattr(readers, "read", strip_reader)
    monkeypatch.setattr(readers, "configured", lambda: {"paddle-vl": {"family": "paddle", "compare_figures_only": True}})
    monkeypatch.setattr(readers, "provider_cfg", lambda spec=None: ("csic", {"model": "Qwen/x", "family": "qwen"}))

    # Case 1: diga-suite:4bit as primary with paddle-vl as --second
    assert (
        cli.main(
            [
                "reread",
                f"{book}/p1/t1",
                "--reader",
                "diga-suite:4bit",
                "--bands",
                "5",
                "--overlap",
                "2",
                "--second",
                "paddle-vl",
                "--box",
                "0",
                "100",
                "1000",
                "460",
            ]
        )
        == 0
    )
    out1 = capsys.readouterr().out
    assert "diga-suite:4bit" in called_readers and "paddle-vl" in called_readers
    assert "agreed on" in out1

    # Case 2: vlm as primary with diga-vlm:4bit as --second
    called_readers.clear()
    assert (
        cli.main(
            [
                "reread",
                f"{book}/p1/t1",
                "--reader",
                "vlm",
                "--bands",
                "5",
                "--overlap",
                "2",
                "--second",
                "diga-vlm:4bit",
                "--box",
                "0",
                "100",
                "1000",
                "460",
            ]
        )
        == 0
    )
    out2 = capsys.readouterr().out
    assert "vlm" in called_readers and "diga-vlm:4bit" in called_readers
    assert "DIFFER" in out2

    el = Element(lib.Ref(book, 1, "t1"))
    rids = [e["reading"] for e in el.events() if e["event"] == "reading"][-2:]
    second_rid, first_rid = rids
    assert cli.main(["agree", f"{book}/p1/t1", first_rid, second_rid, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    differ = [c for c in report["cells"] if c["state"] == "differ"]
    assert [(c["a"], c["b"]) for c in differ] == [("149", "999")]
