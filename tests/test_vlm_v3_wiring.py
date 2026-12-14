"""Tests for DigaVLM v3 Task E (blocks) and Task F (structure) training and local inference wiring."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading

from PIL import Image
import pymupdf
import pytest

from diga import blocks, cli, lib, readers, structure
from diga.element import Element
from diga.models import diga_bridge, vlm_reader
from diga.models.format import BLOCKS_PROMPT, STRUCTURE_PROMPT


class _MockLlamaServer:
    """Ephemeral loopback llama.cpp server stub supporting /props and SSE /completion."""

    def __init__(self, handler_fn):
        self.handler_fn = handler_fn
        self.requests: list[dict] = []
        self.media_marker = "<__media_test__>"
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                if self.path == "/props":
                    body = json.dumps(
                        {
                            "modalities": {"vision": True},
                            "media_marker": parent.media_marker,
                            "total_slots": 2,
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                if self.path == "/completion":
                    n = int(self.headers.get("Content-Length") or 0)
                    raw = self.rfile.read(n).decode("utf-8")
                    payload = json.loads(raw)
                    parent.requests.append(payload)
                    reply = parent.handler_fn(payload)
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    chunk = f"data: {json.dumps({'content': reply, 'stop': True})}\n\n".encode("utf-8")
                    self.wfile.write(chunk)
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                    return
                self.send_response(404)
                self.end_headers()

        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self._srv.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)

    def __enter__(self) -> "_MockLlamaServer":
        self._thread.start()
        return self

    def __exit__(self, *args) -> None:
        self._srv.shutdown()
        self._srv.server_close()
        self._thread.join(timeout=2.0)


@pytest.fixture
def sample_book(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("DIGA_BY", "tester")
    doc = pymupdf.open()
    pg = doc.new_page(width=420, height=560)
    pg.insert_text((36, 48), "FUNCTIONS OF ANGLES  65")
    pg.insert_text((36, 120), "Pays | 1934 | 1935")
    pg.insert_text((36, 170), "France | 120 | 140")
    pdf = tmp_path / "book.pdf"
    doc.save(pdf)
    doc.close()
    assert cli.main(["add", str(pdf), "--slug", "book", "--from", "wiring test"]) == 0
    return tmp_path


# ---------------------------------------------------------------------------
# 1. train_vlm.py: v3 multi-task focus preservation & per-task val loss
# ---------------------------------------------------------------------------


def test_train_vlm_v3_multitask_focus_preserves_blocks_structure_and_auxiliary_tasks(tmp_path: Path):
    pytest.importorskip("torch")
    from diga.models.train_vlm import _VlmSftDataset, build_arg_parser

    ap = build_arg_parser()
    args = ap.parse_args(["--data", "/tmp/d", "--out", "/tmp/o", "--v3-focus"])
    assert args.v3_focus is True
    assert args.stage2_focus is False

    split_dir = tmp_path / "train"
    (split_dir / "images").mkdir(parents=True)
    Image.new("RGB", (64, 64), (245, 245, 245)).save(split_dir / "images" / "p.jpg")
    Image.new("RGB", (64, 64), (245, 245, 245)).save(split_dir / "images" / "blk_p0001_blocks_clean_0.jpg")
    Image.new("RGB", (64, 64), (245, 245, 245)).save(split_dir / "images" / "tbl_p0001_blocks_clean_0.jpg")

    tbl_target = (
        "COLS: label[20-200] | c01[210-400] | c02[410-600]\n"
        "R 100-120 | France | 10 | 20\n"
        "R 130-150 | Total | 10 | 20"
    )
    recs = [
        {"task": "table", "slug": "book-a", "image": "images/p.jpg", "prompt": "tbl", "target": tbl_target},
        {"task": "table_hint", "slug": "book-a", "image": "images/p.jpg", "prompt": "tbl+hint", "target": tbl_target},
        # Legacy bad table with _blocks_ filename -> still purged in table task
        {
            "task": "table",
            "slug": "purged-tbl-blocks",
            "image": "images/tbl_p0001_blocks_clean_0.jpg",
            "prompt": "tbl",
            "target": tbl_target,
        },
        # Real Task E blocks sample (even with _blocks_ in image filename) -> MUST stay 100%
        {
            "task": "blocks",
            "slug": "book-b",
            "image": "images/blk_p0001_blocks_clean_0.jpg",
            "prompt": BLOCKS_PROMPT,
            "target": "B display [100,100,800,150] | $$x^2 = 1$$",
        },
        {
            "task": "blocks",
            "slug": "book-c",
            "image": "images/p.jpg",
            "prompt": BLOCKS_PROMPT,
            "target": "B paragraph [50,100,900,160] | Hello world.",
        },
        # Task F structure samples -> MUST stay 100%
        {
            "task": "structure",
            "slug": "book-b",
            "image": "images/p.jpg",
            "prompt": STRUCTURE_PROMPT,
            "target": "^1 PAYS = label\nrole r002 total",
        },
        {
            "task": "structure",
            "slug": "book-c",
            "image": "images/p.jpg",
            "prompt": STRUCTURE_PROMPT,
            "target": "^1 YEARS = c01..c02\nspan r001 c01..c02 centre",
        },
        # Auxiliary v3 tasks -> MUST stay 100%
        {"task": "cell", "slug": "book-b", "image": "images/p.jpg", "prompt": "cell", "target": "2) 451"},
        {"task": "page_map", "slug": "book-b", "image": "images/p.jpg", "prompt": "map", "target": "TABLE [10,20,900,800]"},
    ]
    (split_dir / "manifest.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")

    for mode_kw in ({"stage2_focus": True}, {"v3_focus": True}):
        ds = _VlmSftDataset(split_dir, seed=7, **mode_kw)
        counts = ds.task_counts()
        assert counts["table"] == 1
        assert counts["table_hint"] == 1
        assert counts["blocks"] == 2
        assert counts["structure"] == 2
        assert counts["cell"] == 1
        assert counts["page_map"] == 1
        assert all(r["slug"] != "purged-tbl-blocks" for r in ds.records)


def test_train_vlm_val_stratification_and_per_task_val_loss_breakdown(tmp_path: Path, monkeypatch):
    torch = pytest.importorskip("torch")
    from diga.models import train_vlm

    val_dir = tmp_path / "val"
    (val_dir / "images").mkdir(parents=True)
    Image.new("RGB", (32, 32), (240, 240, 240)).save(val_dir / "images" / "v.jpg")

    recs = [
        {"task": "table", "image": "images/v.jpg", "prompt": "p", "target": f"t{i}"}
        for i in range(40)
    ] + [
        {"task": "blocks", "image": "images/v.jpg", "prompt": "p", "target": f"b{i}"}
        for i in range(4)
    ] + [
        {"task": "structure", "image": "images/v.jpg", "prompt": "p", "target": f"s{i}"}
        for i in range(4)
    ]
    (val_dir / "manifest.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")

    # Stratified cap guarantees rare blocks/structure tasks are never crowded out of val_ds
    val_ds = train_vlm._VlmSftDataset(val_dir, max_samples=12, seed=123, stratify_tasks=True)
    counts = val_ds.task_counts()
    assert counts == {"blocks": 4, "structure": 4, "table": 4}

    class _DummyModel:
        def eval(self):
            return self

    def _fake_prepare(_proc, _img, _prompt, target, _mp, _msl):
        tag = {"t": 0, "b": 1, "s": 2}[target[0]]
        return {"tag": torch.tensor([tag])}

    def _fake_loss(_model, batch):
        val = {0: 0.25, 1: 0.50, 2: 0.75}[int(batch["tag"].item())]
        return torch.tensor(val, dtype=torch.float32)

    monkeypatch.setattr(train_vlm, "_prepare_sample", _fake_prepare)
    monkeypatch.setattr(train_vlm, "_chunked_causal_lm_loss", _fake_loss)

    overall, by_task = train_vlm._eval_val_loss_by_task(
        _DummyModel(),
        processor=None,
        val_ds=val_ds,
        device=torch.device("cpu"),
        max_pixels=500_000,
        max_seq_len=2048,
        max_items=9,
    )
    assert by_task == {"blocks": 0.5, "structure": 0.75, "table": 0.25}
    assert overall == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# 2. DigaVLM.read_blocks & DigaVLM.propose_structure (HTTP server & fallback)
# ---------------------------------------------------------------------------


TASK_E_DSL = "\n".join(
    [
        "G [40,80,960,640] | left column",
        "B running-head [240,50,760,72] | [FUNCTIONS OF ANGLES.]{.smallcaps}",
        "B heading [80,90,900,130] | **62. Sine of the Difference.**",
        r"B display [180,150,820,200] | $$\sin^2 x + \cos^2 x = 1. \tag{3}$$",
        "B paragraph [80,220,900,270] | Seal ▣ shown beside Eq. (3) and Fig. 41.",
        "PIC [140,225,180,255] | official stamp",
        "B table [60,300,940,560] {part=t01} | ▦",
        "/G",
        "FIG 41 [520,660,920,880]",
        "CAP [650,855,780,875] | Fig. 41.",
        "SHOW | A right triangle diagram.",
        "LBL [600,720,620,735] | A",
        r"LBL | $\alpha$",
        "/FIG",
        "NOTES | Bottom margin trimmed.",
    ]
)

TASK_F_DSL = "\n".join(
    [
        "^1-2 PAYS = label",
        "^1 COMMERCE GÉNÉRAL = cg_brut..cg_val",
        "^2 au brut = cg_brut",
        "^2 au net = cg_net",
        "^2 VALEURS = cg_val",
        "role r001 section wide",
        "role r004 subtotal",
        "role r005 total",
        "span r002 cg_brut..cg_net centre",
        "span r002 label centre through r003",
    ]
)


def test_diga_vlm_read_blocks_and_propose_structure_over_http_and_fallback(monkeypatch):
    def _route(payload: dict) -> str:
        pstr = payload["prompt"]["prompt_string"]
        if BLOCKS_PROMPT[:40] in pstr:
            return TASK_E_DSL
        if STRUCTURE_PROMPT[:40] in pstr:
            return TASK_F_DSL
        raise AssertionError(f"unexpected prompt: {pstr[:80]}")

    with _MockLlamaServer(_route) as srv:
        monkeypatch.setenv("DIGA_VLM_SERVER", srv.url)
        vlm = vlm_reader.DigaVLM(server_url=srv.url)
        assert vlm.server_client is not None

        img = Image.new("RGB", (320, 420), (250, 250, 250))
        blk_res = vlm.read_blocks(img, max_tokens=2048)
        assert blk_res["raw_text"] == TASK_E_DSL
        assert len(blk_res["blocks"]) == 5
        assert len(blk_res["groups"]) == 1
        assert len(blk_res["figures"]) == 1
        assert blk_res["notes"] == "Bottom margin trimmed."

        d_blocks, d_figs = blocks.parse(blk_res["got"])
        assert any(b["role"] == "display" and r"\tag{3}" in b["marked"] for b in d_blocks)
        assert any(b["role"] == "table" and b.get("said_part") == "t01" for b in d_blocks)
        assert any(b.get("pictures") == [[140.0, 225.0, 180.0, 255.0]] for b in d_blocks)
        assert d_figs[0]["number"] == "41"
        assert d_figs[0]["box"] == [520.0, 660.0, 920.0, 880.0]

        cols = ["label", "cg_brut", "cg_net", "cg_val"]
        rows = [
            ["EUROPE", "", "", ""],
            ["France", "50", "", "120"],
            ["", "30", "25", "80"],
            ["Sous-total", "80", "25", "200"],
            ["Total", "80", "25", "200"],
        ]
        st_res = vlm.propose_structure(img, cols, rows, row_ids=["r001", "r002", "r003", "r004", "r005"])
        assert st_res["raw_text"] == TASK_F_DSL
        assert len(st_res["header"]) == 5
        assert st_res["roles"]["r001"] == {"role": "section", "wide": True}
        assert st_res["roles"]["r005"] == {"role": "total", "wide": False}
        assert st_res["spans"]["r002"] == [
            {"cols": ["cg_brut", "cg_net"], "anchor": "cg_brut", "align": "centre"},
            {"cols": ["label"], "anchor": "label", "align": "centre", "down": ["r003"]},
        ]

        # Verify HTTP requests carried multimodal image data and correct prompts
        assert len(srv.requests) == 2
        assert len(srv.requests[0]["prompt"]["multimodal_data"]) == 1
        assert "COLUMNS: label | cg_brut | cg_net | cg_val" in srv.requests[1]["prompt"]["prompt_string"]
        assert "r002 | France | 50 |  | 120" in srv.requests[1]["prompt"]["prompt_string"]

    # Also verify non-server (PyTorch fallback) path delegates cleanly through generate()
    stub = vlm_reader.DigaVLM.__new__(vlm_reader.DigaVLM)
    stub.server_client = None
    stub.has_adapter = True
    stub.generate = lambda image, prompt, **kw: TASK_E_DSL if BLOCKS_PROMPT[:30] in prompt else TASK_F_DSL
    fb_blk = stub.read_blocks(Image.new("RGB", (64, 64), (255, 255, 255)))
    assert len(fb_blk["blocks"]) == 5 and len(fb_blk["figures"]) == 1
    fb_st = stub.propose_structure(Image.new("RGB", (64, 64), (255, 255, 255)), cols, rows)
    assert len(fb_st["header"]) == 5 and "r002" in fb_st["spans"]


# ---------------------------------------------------------------------------
# 3. blocks._read_blocks_local: Task E DSL + legacy JSON + text fallback
# ---------------------------------------------------------------------------


def test_blocks_read_local_native_task_e_dsl_and_crop_remapping(sample_book, monkeypatch):
    # Record table t01 on page 1 so blocks.read links {part=t01} cleanly
    t01 = Element(lib.Ref("book", 1, "t01"))
    t01.add_reading(
        "table",
        [{"id": "label", "name": "Pays"}, {"id": "c01", "name": "1934"}],
        [{"id": "r001", "cells": {"label": "France", "c01": "120"}}],
        {"reader": "diga-suite:4bit"},
        "tester",
        box=[60.0, 300.0, 940.0, 560.0],
    )

    monkeypatch.setattr(
        readers,
        "ask_page",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("cloud ask_page must not run")),
    )
    monkeypatch.setattr(
        diga_bridge,
        "read_element",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("text fallback should not run when DSL succeeds")),
    )

    with _MockLlamaServer(lambda _p: TASK_E_DSL) as srv:
        monkeypatch.setenv("DIGA_VLM_SERVER", srv.url)
        monkeypatch.setenv("DIGA_VLM_BLOCKS_DSL", "1")

        got = blocks.read("diga-suite:4bit", "book", 1, own="text")
        cols, rows, method, notes = got["text"]
        assert cols == [{"id": "text", "name": "text"}]
        assert method["blocks_dsl"] is True
        assert method["reader"] == "diga-vlm:4bit"
        assert notes == "Bottom margin trimmed."

        disp = next(r for r in rows if r["role"] == "display")
        assert disp["marked"]["text"] == r"$$\sin^2 x + \cos^2 x = 1. \tag{3}$$"
        assert disp["path"] == [{"label": "left column", "box": [40.0, 80.0, 960.0, 640.0]}]

        tbl_row = next(r for r in rows if r["role"] == "table")
        assert tbl_row["part"] == "book/p1/t01"
        assert tbl_row["cells"]["text"] == blocks.PART

        assert len(got["figures"]) == 1
        fig_info, _fcols, frows = got["figures"][0]
        assert fig_info["number"] == "41"
        assert fig_info["box"] == [520.0, 660.0, 920.0, 880.0]
        assert any(r["role"] == "caption" and r["cells"]["text"] == "Fig. 41." for r in frows)

        # Cropped read maps crop-relative permille boxes into full-page permille accurately
        got_crop = blocks.read("diga-suite:4bit", "book", 1, box=[0.0, 0.0, 500.0, 1000.0], own="text")
        crop_disp = next(r for r in got_crop["text"][1] if r["role"] == "display")
        assert crop_disp["box"] == [90.0, 150.0, 410.0, 200.0]


def test_blocks_read_local_json_fallback_and_text_reader_fallback(sample_book, monkeypatch):
    monkeypatch.setattr(
        readers,
        "ask_page",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("cloud ask_page must not run")),
    )

    json_reply = "```json\n" + json.dumps(
        {
            "blocks": [
                {"role": "heading", "text": "LEGACY JSON HEADING", "box_2d": [100, 100, 140, 800]},
                {"role": "display", "text": "$$a^2 + b^2 = c^2$$", "box_2d": [200, 200, 240, 700]},
            ],
            "figures": [],
            "notes": "from json",
        }
    ) + "\n```"

    with _MockLlamaServer(lambda _p: json_reply) as srv:
        monkeypatch.setenv("DIGA_VLM_SERVER", srv.url)
        monkeypatch.delenv("DIGA_VLM_BLOCKS_DSL", raising=False)
        got = blocks.read("diga-suite:4bit", "book", 1, own="text")
        _cols, rows, method, notes = got["text"]
        assert method["blocks_dsl"] is False
        assert notes == "from json"
        assert [(r["role"], r["cells"]["text"]) for r in rows] == [
            ("heading", "LEGACY JSON HEADING"),
            ("display", "a^2 + b^2 = c^2"),
        ]
        assert rows[1]["marked"]["text"] == "$$a^2 + b^2 = c^2$$"

    # When server emits plain non-DSL/non-JSON output, fall back cleanly to diga_bridge.read_element("text")
    fallback_calls: list[tuple] = []

    def _fake_text_read(reader, slug, page, kind, *, box=None, hint=None, rotate=0.0, head=None):
        fallback_calls.append((reader, slug, page, kind))
        return (
            [{"id": "text", "name": "text"}],
            [{"id": "r001", "cells": {"text": "Fallback line."}, "box": [80.0, 150.0, 880.0, 180.0]}],
            {"reader": reader, "family": "diga-vlm", "model": f"{reader}-v1"},
            None,
        )

    monkeypatch.setattr(diga_bridge, "read_element", _fake_text_read)
    with _MockLlamaServer(lambda _p: "unstructured plain output without tags") as srv:
        monkeypatch.setenv("DIGA_VLM_SERVER", srv.url)
        got_fb = blocks.read("diga-suite:4bit", "book", 1, own="text")
        assert fallback_calls == [("diga-vlm:4bit", "book", 1, "text")]
        assert got_fb["text"][1][0]["cells"]["text"] == "Fallback line."


# ---------------------------------------------------------------------------
# 4. structure.propose: local zero-cloud DigaVLM path & safe fallbacks
# ---------------------------------------------------------------------------


def test_structure_propose_local_zero_cloud_vlm_applies_cleanly(sample_book, tmp_path: Path, monkeypatch):
    el = Element(lib.Ref.parse("book/p1/t1"))
    cols = [
        {"id": "label", "name": "label"},
        {"id": "cg_brut", "name": "cg_brut"},
        {"id": "cg_net", "name": "cg_net"},
        {"id": "cg_val", "name": "cg_val"},
    ]
    rows = [
        {"id": "r001", "cells": {"label": "EUROPE", "cg_brut": "", "cg_net": "", "cg_val": ""}},
        {"id": "r002", "cells": {"label": "France", "cg_brut": "50", "cg_net": "", "cg_val": "120"}},
        {"id": "r003", "cells": {"label": "", "cg_brut": "30", "cg_net": "25", "cg_val": "80"}},
        {"id": "r004", "cells": {"label": "Sous-total", "cg_brut": "80", "cg_net": "25", "cg_val": "200"}},
        {"id": "r005", "cells": {"label": "Total", "cg_brut": "80", "cg_net": "25", "cg_val": "200"}},
    ]
    el.add_reading("table", cols, rows, {"reader": "diga-suite:4bit"}, "tester")
    st = el.state()

    monkeypatch.setattr(
        readers,
        "_ask",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("cloud readers._ask must not run")),
    )
    monkeypatch.setattr(
        readers,
        "ask_page",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("cloud readers.ask_page must not run")),
    )
    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")

    # Include one invalid span (r003 has values in BOTH cg_brut and cg_net) to verify validation filters it out
    vlm_dsl = TASK_F_DSL + "\nspan r003 cg_brut..cg_net centre\n"
    with _MockLlamaServer(lambda _p: vlm_dsl) as srv:
        monkeypatch.setenv("DIGA_VLM_SERVER", srv.url)
        lines = structure.propose(el, st)
        assert len(srv.requests) == 1

    text = "\n".join(lines)
    parsed = structure.parse_structure(text, st)
    assert structure.check_header(parsed["header"], st["columns"]) == []
    assert ("COMMERCE GÉNÉRAL", ["cg_brut", "cg_net", "cg_val"], [1, 1]) in [
        (h["text"], h["cols"], h["levels"]) for h in parsed["header"]
    ]
    role_map = {r: (role, wide) for r, role, wide in parsed["roles"]}
    assert role_map["r001"] == ("section", True)
    assert role_map["r004"] == ("subtotal", False)
    assert role_map["r005"] == ("total", False)

    # Valid horizontal and vertical brace spans kept; invalid r003 span rejected
    span_sigs = {(r, tuple(cs), align, tuple(down)) for r, cs, align, _a, down in parsed["spans"]}
    assert ("r002", ("cg_brut", "cg_net"), "centre", ()) in span_sigs
    assert ("r002", ("label",), "centre", ("r003",)) in span_sigs
    assert not any(r == "r003" for r, _cs, _al, _an, _dn in parsed["spans"])

    # Proposed structure applies cleanly via dig-a structure --apply
    sfile = tmp_path / "local_vlm_structure.txt"
    sfile.write_text(text + "\n", encoding="utf-8")
    assert cli.main(["structure", "book/p1/t1", "--apply", str(sfile), "--seen", "checked against scan"]) == 0
    applied = el.state()
    assert len(applied["header"]) == 5
    assert applied["roles"]["r001"]["role"] == "section"
    assert len(applied["spans"]["r002"]) == 2


def test_structure_propose_local_vlm_safe_fallback_when_offline_or_empty(sample_book, monkeypatch):
    el = Element(lib.Ref.parse("book/p1/t2"))
    cols = [
        {"id": "label", "name": "label"},
        {"id": "tons_british", "name": "British"},
        {"id": "tons_imported", "name": "Imported"},
    ]
    rows = [{"id": "r001", "cells": {"label": "Coal", "tons_british": "10", "tons_imported": "5"}}]
    el.add_reading("table", cols, rows, {"reader": "diga-suite:4bit"}, "tester")
    st = el.state()

    monkeypatch.setattr(readers, "default_reader", lambda kind="table": "diga-suite:4bit")

    # 1. Server disabled/offline -> falls back cleanly to column-id drafting
    monkeypatch.setenv("DIGA_VLM_SERVER", "off")
    lines_off = structure.propose(el, st)
    assert "^1 tons = tons_british..tons_imported" in lines_off

    # 2. Server returns empty / garbage DSL -> falls back cleanly to column-id drafting
    with _MockLlamaServer(lambda _p: "") as srv:
        monkeypatch.setenv("DIGA_VLM_SERVER", srv.url)
        lines_empty = structure.propose(el, st)
        assert len(srv.requests) == 1
        assert "^1 tons = tons_british..tons_imported" in lines_empty

    # 3. DIGA_VLM_STRUCTURE=0 skips local server call entirely
    with _MockLlamaServer(lambda _p: TASK_F_DSL) as srv:
        monkeypatch.setenv("DIGA_VLM_SERVER", srv.url)
        monkeypatch.setenv("DIGA_VLM_STRUCTURE", "0")
        lines_disabled = structure.propose(el, st)
        assert srv.requests == []
        assert "^1 tons = tons_british..tons_imported" in lines_disabled
