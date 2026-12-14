"""DigaVLM: Custom-trained Grounded Faithful Historical Document VLM.

Built on Qwen3.5-4B hybrid linear-attention + full-attention vision-language
architecture (datalab-to/chandra-ocr-2 base) fine-tuned across ALL vision,
vision-merger, Gated-DeltaNet linear-attention, full-attention, and MLP layers
on dig-a's multi-century verified historical corpus + realistic phone-photo
degradations.

Capabilities:
- Grounded Faithful Table (GFT) extraction returning columns[x0-x1],
  rows[y0-y1], roles, headers, notes, and exact cell bounding boxes.
- Faithful running text / footnotes / equations with line y0-y1 coordinates.
- 400-DPI zoomed single-cell arbitration for resolving cross-family disagreements.
- Fits comfortably in 12 GB VRAM (bf16 ~8.5 GB, or 4-bit ~3.8 GB) and respects
  dig-a's shared GPU lock when invoked through dig-a.
"""
from __future__ import annotations

import base64
import io
import json
import math
import os
from pathlib import Path
import threading
from typing import Any
import urllib.error
import urllib.request

from PIL import Image
try:
    import torch
except ModuleNotFoundError:  # lean .venv without torch (uses llama-server HTTP client)
    torch = None  # type: ignore[assignment]

from . import models_dir
from .format import (
    ARBITRATE_PROMPT,
    BLOCKS_PROMPT,
    TABLE_PROMPT,
    TEXT_PROMPT,
    blocks_to_diga_got,
    build_structure_prompt,
    gft_to_diga_reading,
    parse_blocks,
    parse_structure,
    parse_table,
    parse_text,
)
try:
    from .metrics import is_figure_cell
except ModuleNotFoundError:  # lean .venv without rapidfuzz
    def is_figure_cell(val: str) -> bool:
        s = (val or "").strip()
        if not s:
            return False
        digits = sum(c.isdigit() for c in s)
        letters = sum(c.isalpha() for c in s)
        return digits > 0 and digits >= letters


def _maybe_inference_mode(fn: Any) -> Any:
    return torch.inference_mode()(fn) if torch is not None else fn

DEFAULT_BASE_MODEL = "datalab-to/chandra-ocr-2"

# Exact linear modules across Vision Encoder, Merger, Gated-DeltaNet & Full-Attention + MLP
QWEN35_LORA_TARGETS = [
    # Full-attention layers (every 4th layer)
    "q_proj",
    "k_proj",
    "v_proj",
    "o_proj",
    # Gated-DeltaNet linear-attention layers (75% of Qwen3.5 layers!)
    "in_proj_qkv",
    "in_proj_z",
    "out_proj",
    # MLP layers (all 32 layers)
    "gate_proj",
    "up_proj",
    "down_proj",
    # Vision encoder & projector merger
    "qkv",
    "proj",
    "linear_fc1",
    "linear_fc2",
]


def _fit_pixels(img: Image.Image, max_pixels: int) -> Image.Image:
    w, h = img.size
    if w * h <= max_pixels:
        return img
    scale = (max_pixels / float(w * h)) ** 0.5
    return img.resize((max(32, int(w * scale)), max(32, int(h * scale))), Image.Resampling.LANCZOS)


DEFAULT_VLM_SERVER_URL = "http://127.0.0.1:18795"


_PLACEHOLDER_CELLS = frozenset({"", "-", "—", "–", "»", "..."})


def _is_placeholder_tail_rows(rows: list[list[str]], *, min_tail: int, require_identical: bool) -> bool:
    """Detect trailing placeholder/counting-label loops across all non-label columns."""
    if len(rows) < min_tail:
        return False
    tail = rows[-min_tail:]
    bodies_1 = [tuple(c.strip() for c in r[1:]) for r in tail if len(r) >= 2]
    if (
        len(bodies_1) == min_tail
        and bodies_1[0]
        and all(all(c in _PLACEHOLDER_CELLS for c in b) for b in bodies_1)
        and (not require_identical or len(set(bodies_1)) == 1)
    ):
        return True
    # Also catch 4+ column multi-label tables (e.g. "1.ª | Prov1 | — | —") where col 1 is
    # non-numeric text and all >=2 remaining body columns collapse to identical placeholders.
    if all(len(r) >= 4 for r in tail) and not any(is_figure_cell(r[1]) for r in tail):
        bodies_2 = [tuple(c.strip() for c in r[2:]) for r in tail]
        if (
            bodies_2[0]
            and all(all(c in _PLACEHOLDER_CELLS for c in b) for b in bodies_2)
            and (not require_identical or len(set(bodies_2)) == 1)
        ):
            return True
    return False


def _should_stop_stream(text: str) -> bool:
    """Detect runaway GFT generation loops mid-stream so fast servers never waste tokens."""
    if len(text) < 80:
        return False
    first_nl = text.find("\n")
    if first_nl == -1 and text.count("|") >= 38:
        return True
    # 1. Identical repeating chunk (4x 96+ chars)
    if len(text) >= 512:
        for win in (96, 140, 200):
            if len(text) >= win * 4:
                chunk = text[-win:]
                if text[-win * 4 :] == chunk * 4:
                    return True
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    # 2. 6+ consecutive empty R rows
    if len(lines) >= 6:
        tail = lines[-6:]
        if all(
            ln.startswith("R") and "|" in ln and not ln.split("|", 1)[1].replace("|", "").strip()
            for ln in tail
        ):
            return True
    # 3. 10+ trailing rows whose non-label body cells are identical placeholder dashes
    r_lines = [ln for ln in lines if ln.startswith("R ") or ln.startswith("R|")]
    if len(r_lines) >= 12:
        tail_rows = [[p.strip() for p in ln.split("|")[1:]] for ln in r_lines[-10:]]
        if _is_placeholder_tail_rows(tail_rows, min_tail=10, require_identical=True):
            return True
    return False


class _LlamaServerClient:
    """Zero-dependency HTTP/SSE client for a local llama.cpp multimodal server (3.5-4.5x faster decode)."""

    def __init__(self, base_url: str, media_marker: str, *, total_slots: int = 4):
        self.base_url = base_url.rstrip("/")
        self.media_marker = media_marker
        self.total_slots = max(1, int(total_slots or 4))
        self._http_sem = threading.Semaphore(self.total_slots)

    @classmethod
    def connect(cls, base_url: str | None = None, *, timeout: float = 1.5) -> "_LlamaServerClient | None":
        if os.environ.get("DIGA_VLM_BACKEND", "").strip().lower() == "pytorch":
            return None
        url = (base_url or os.environ.get("DIGA_VLM_SERVER") or DEFAULT_VLM_SERVER_URL).strip().rstrip("/")
        if not url or url.lower() in ("off", "none", "false", "0"):
            return None
        try:
            with urllib.request.urlopen(f"{url}/props", timeout=timeout) as resp:
                props = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None
        if not (props.get("modalities") or {}).get("vision"):
            return None
        mm = props.get("media_marker")
        if not isinstance(mm, str) or not mm:
            return None
        total_slots = max(1, int(props.get("total_slots") or 4))
        return cls(url, mm, total_slots=total_slots)

    def _refresh_media_marker(self, *, timeout: float = 1.5) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base_url}/props", timeout=timeout) as resp:
                props = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return False
        mm = props.get("media_marker")
        if isinstance(mm, str) and mm and mm != self.media_marker:
            self.media_marker = mm
            return True
        return False

    def generate(
        self,
        img: Image.Image,
        prompt: str,
        *,
        max_new_tokens: int = 3500,
        max_pixels: int = 2_200_000,
        repetition_penalty: float = 1.0,
        assistant_prefix: str = "",
        do_sample: bool = False,
        temperature: float = 0.0,
        cache_prompt: bool = True,
    ) -> str:
        rgb = _fit_pixels(img.convert("RGB"), max_pixels)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=92, optimize=False)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        def _build_req() -> urllib.request.Request:
            # Bare media_marker matches llama.cpp's Qwen3.5 mtmd chat template token-for-token
            # (mtmd itself injects <|vision_start|> and <|vision_end|> around the image embeddings).
            pstr = (
                f"<|im_start|>user\n{self.media_marker}{prompt}<|im_end|>\n"
                f"<|im_start|>assistant\n<think>\n\n</think>\n\n{assistant_prefix}"
            )
            payload: dict[str, Any] = {
                "prompt": {"prompt_string": pstr, "multimodal_data": [b64]},
                "temperature": float(temperature) if (do_sample and temperature > 0) else 0.0,
                "top_p": 0.92 if (do_sample and temperature > 0) else 1.0,
                "n_predict": int(max_new_tokens),
                "repeat_penalty": float(repetition_penalty),
                "cache_prompt": bool(cache_prompt),
                "stop": ["<|im_end|>", "<|endoftext|>"],
                "stream": True,
            }
            return urllib.request.Request(
                f"{self.base_url}/completion",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )

        chunks: list[str] = []
        n_tok = 0
        with self._http_sem:
            for attempt in range(2):
                req = _build_req()
                try:
                    with urllib.request.urlopen(req, timeout=300) as resp:
                        for raw_ln in resp:
                            ln = raw_ln.decode("utf-8", "replace").strip()
                            if not ln.startswith("data:"):
                                continue
                            data_s = ln[5:].strip()
                            if not data_s or data_s == "[DONE]":
                                break
                            obj = json.loads(data_s)
                            c = obj.get("content") or ""
                            if c:
                                chunks.append(c)
                                n_tok += 1
                                if n_tok % 32 == 0 and _should_stop_stream(assistant_prefix + "".join(chunks)):
                                    break
                            if obj.get("stop"):
                                break
                    break
                except urllib.error.HTTPError as exc:
                    if exc.code == 400 and attempt == 0 and self._refresh_media_marker():
                        chunks.clear()
                        n_tok = 0
                        continue
                    raise
        text = assistant_prefix + "".join(chunks)
        if "</think>" in text:
            text = text.split("</think>", 1)[1]
        return text.strip()


def _sanitize_vlm_hint(hint: str | None) -> str:
    """Keep concise schema hints for DigaVLM and drop multi-paragraph cloud-LLM prose essays."""
    if not hint:
        return ""
    text = hint.strip()
    if not text:
        return ""
    if os.environ.get("DIGA_VLM_RAW_HINT", "").strip().lower() in ("1", "true", "yes"):
        return text
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(text) > 320 or len(lines) > 3:
        return ""
    return " ".join(lines)


class DigaVLM:
    """High-speed grounded faithful historical document VLM."""

    def __init__(
        self,
        adapter_dir: Path | str | None = None,
        base_model: str = DEFAULT_BASE_MODEL,
        *,
        load_in_4bit: bool = False,
        device: str | None = None,
        max_pixels: int = 2_200_000,
        server_url: str | None = None,
    ):
        self.base_model = base_model
        self.max_pixels = max_pixels
        if adapter_dir is not None:
            self.adapter_dir = Path(adapter_dir)
        else:
            merged_dir = models_dir() / "diga_vlm" / "merged"
            best_dir = models_dir() / "diga_vlm" / "best_adapter"
            self.adapter_dir = merged_dir if (merged_dir / "config.json").exists() else best_dir
        self.device = device or ("cuda:0" if (torch is not None and torch.cuda.is_available()) else "cpu")

        # Fast path: connect to a live local llama.cpp multimodal server (~50-60 tok/s, 0s cold load,
        # no redundant 4-8 GB PyTorch weight allocation in VRAM). Falls back transparently to PyTorch.
        self.server_client: _LlamaServerClient | None = None
        if server_url != "pytorch":
            self.server_client = _LlamaServerClient.connect(server_url)
        if self.server_client is not None:
            self.processor = None
            self.model = None
            self.has_adapter = True
            return

        if torch is None:
            raise RuntimeError("DigaVLM PyTorch fallback requires torch (or start local llama-server)")

        from transformers import AutoModelForImageTextToText, AutoProcessor

        # Check if adapter_dir is actually a merged full model or a PEFT adapter
        is_peft = self.adapter_dir.exists() and (self.adapter_dir / "adapter_config.json").exists()
        is_merged = self.adapter_dir.exists() and (self.adapter_dir / "config.json").exists() and not is_peft

        load_src = str(self.adapter_dir) if is_merged else base_model
        self.processor = AutoProcessor.from_pretrained(load_src, local_files_only=is_merged)

        load_kw: dict[str, Any] = {"dtype": torch.bfloat16, "local_files_only": is_merged}
        if load_in_4bit and self.device.startswith("cuda"):
            from transformers import BitsAndBytesConfig

            load_kw["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_compute_dtype=torch.bfloat16,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
            )
            load_kw["device_map"] = {"": self.device}
        else:
            load_kw["device_map"] = {"": self.device} if self.device.startswith("cuda") else None

        model = AutoModelForImageTextToText.from_pretrained(load_src, **load_kw)
        if is_peft:
            from peft import PeftModel

            model = PeftModel.from_pretrained(model, str(self.adapter_dir))
            if not load_in_4bit:
                model = model.merge_and_unload()
        if not self.device.startswith("cuda"):
            model = model.to(self.device)
        self.model = model.eval()
        self.has_adapter = is_peft or is_merged

    @classmethod
    def from_server(
        cls,
        base_url: str,
        media_marker: str,
        *,
        max_pixels: int = 2_200_000,
        total_slots: int = 4,
    ) -> "DigaVLM":
        """Create a lightweight DigaVLM bound directly to a probed llama-server."""
        vlm = cls.__new__(cls)
        vlm.base_model = DEFAULT_BASE_MODEL
        vlm.max_pixels = max_pixels
        vlm.adapter_dir = models_dir() / "diga_vlm" / "best_adapter"
        vlm.device = "cpu"
        vlm.server_client = _LlamaServerClient(base_url, media_marker, total_slots=total_slots)
        vlm.processor = None
        vlm.model = None
        vlm.has_adapter = True
        return vlm

    @_maybe_inference_mode
    def generate(
        self,
        img: Image.Image,
        prompt: str,
        *,
        max_new_tokens: int = 3500,
        max_pixels: int | None = None,
        repetition_penalty: float = 1.0,
        assistant_prefix: str = "",
        do_sample: bool = False,
        temperature: float = 0.0,
        cache_prompt: bool = True,
    ) -> str:
        if self.server_client is not None:
            return self.server_client.generate(
                img,
                prompt,
                max_new_tokens=max_new_tokens,
                max_pixels=max_pixels or self.max_pixels,
                repetition_penalty=repetition_penalty,
                assistant_prefix=assistant_prefix,
                do_sample=do_sample,
                temperature=temperature,
                cache_prompt=cache_prompt,
            )

        if torch is None:
            raise RuntimeError("DigaVLM PyTorch generation requires torch (or a live llama-server)")

        from transformers import StoppingCriteria, StoppingCriteriaList

        tok_ref = self.processor.tokenizer

        class _RepeatStop(StoppingCriteria):
            def __init__(self, start_len: int, window: int = 32, repeats: int = 4):
                self.start_len = start_len
                self.window = window
                self.repeats = repeats

            def __call__(self, input_ids: torch.LongTensor, scores: torch.FloatTensor, **kw) -> bool:
                gen_len = input_ids.shape[1] - self.start_len
                if gen_len < 64 or gen_len % 16 != 0:
                    return False
                # 1. Catch identical token-window loops (e.g. repeated rows or HTML tags)
                if gen_len >= self.window * self.repeats:
                    tail = input_ids[0, -self.window * self.repeats :].tolist()
                    chunk = tail[-self.window :]
                    if all(
                        tail[i * self.window : (i + 1) * self.window] == chunk
                        for i in range(self.repeats - 1)
                    ):
                        return True
                # 2. Catch counting COLS loops, consecutive empty rows, and placeholder-dash loops
                if gen_len % 64 == 0:
                    txt = tok_ref.decode(input_ids[0, self.start_len :].tolist(), skip_special_tokens=True)
                    if _should_stop_stream(txt):
                        return True
                return False

        rgb = _fit_pixels(img.convert("RGB"), max_pixels or self.max_pixels)
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image", "image": rgb},
                    {"type": "text", "text": prompt},
                ],
            }
        ]
        if assistant_prefix:
            prompt_text = self.processor.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True
            ) + assistant_prefix
            inputs = self.processor(text=[prompt_text], images=[rgb], return_tensors="pt")
        else:
            inputs = self.processor.apply_chat_template(
                messages,
                tokenize=True,
                add_generation_prompt=True,
                return_dict=True,
                return_tensors="pt",
            )
        inputs = {k: v.to(self.model.device) if hasattr(v, "to") else v for k, v in inputs.items()}
        start = inputs["input_ids"].shape[1]
        eos_ids: list[int] = []
        for cand in (
            getattr(self.processor.tokenizer, "eos_token_id", None),
            getattr(self.model.generation_config, "eos_token_id", None),
        ):
            if isinstance(cand, int) and cand not in eos_ids:
                eos_ids.append(cand)
            elif isinstance(cand, (list, tuple)):
                for cid in cand:
                    if isinstance(cid, int) and cid not in eos_ids:
                        eos_ids.append(cid)
        gen_kw: dict[str, Any] = {
            "max_new_tokens": max_new_tokens,
            "do_sample": do_sample,
            "repetition_penalty": repetition_penalty,
            "use_cache": True,
            "stopping_criteria": StoppingCriteriaList([_RepeatStop(start)]),
        }
        if do_sample and temperature > 0:
            gen_kw["temperature"] = temperature
            gen_kw["top_p"] = 0.92
        if eos_ids:
            gen_kw["eos_token_id"] = eos_ids
        out_ids = self.model.generate(**inputs, **gen_kw)
        text = self.processor.decode(out_ids[0, start:], skip_special_tokens=True)
        if assistant_prefix:
            text = assistant_prefix + text
        # Strip any residual think block if base model emits one
        if "</think>" in text:
            text = text.split("</think>", 1)[1]
        return text.strip()

    @staticmethod
    def _is_degenerate_table(parsed: dict[str, Any]) -> bool:
        rows = parsed.get("rows") or []
        cols = parsed.get("columns") or []
        if not rows or len(cols) > 36:
            return True
        if len(rows) <= 6 and rows[0] and rows[0][0] in {"page", "running_head", "title", "table"}:
            return True
        empty_rows = sum(1 for r in rows if not any(c.strip() for c in r))
        if len(rows) >= 4 and empty_rows / len(rows) >= 0.6:
            return True
        # Catch trailing placeholder/counting-label hallucination loops (e.g. 20+ rows of identical dashes)
        if len(rows) >= 12 and len(cols) >= 2:
            if _is_placeholder_tail_rows(rows, min_tail=12, require_identical=False):
                return True
        return False

    def read_table(
        self,
        img: Image.Image,
        *,
        hint: str | None = None,
        max_new_tokens: int = 7200,
    ) -> dict[str, Any]:
        """Extract a faithful spatially grounded table from a scan/photo crop."""
        clean_hint = _sanitize_vlm_hint(hint)
        prompt = TABLE_PROMPT + (f"\nHint: {clean_hint}" if clean_hint else "")
        # Anchor directly on grounded coordinate syntax ("COLS: label[") so attempt 1 stays
        # spatially grounded without triggering a slow ungrounded retry.
        prefix = "COLS: label[" if self.has_adapter else ""
        raw = self.generate(img, prompt, max_new_tokens=max_new_tokens, assistant_prefix=prefix)
        parsed = parse_table(raw)
        ungrounded = not any(cb is not None for cb in (parsed.get("col_boxes") or []))
        if self.has_adapter and (self._is_degenerate_table(parsed) or ungrounded):
            retry_prompt = (
                prompt
                + "\nOutput EVERY printed data row with [x0-x1] column coordinates and R y0-y1 row spans."
            )
            # Deterministic greedy retry anchored on grounded coordinate syntax ("COLS: label[")
            raw2 = self.generate(
                img,
                retry_prompt,
                max_new_tokens=max_new_tokens,
                assistant_prefix="COLS: label[",
                do_sample=False,
                repetition_penalty=1.06,
            )
            parsed2 = parse_table(raw2)
            grounded2 = any(cb is not None for cb in (parsed2.get("col_boxes") or []))
            if (
                (not self._is_degenerate_table(parsed2) and (self._is_degenerate_table(parsed) or (ungrounded and grounded2)))
                or len(parsed2["rows"]) > len(parsed["rows"])
            ):
                parsed = parsed2
                raw = raw2
        parsed["raw_text"] = raw
        return parsed

    def read_text(
        self,
        img: Image.Image,
        *,
        hint: str | None = None,
        max_new_tokens: int = 3072,
    ) -> dict[str, Any]:
        """Extract faithful line-by-line running text with y0-y1 coordinates."""
        clean_hint = _sanitize_vlm_hint(hint)
        prompt = TEXT_PROMPT + (f"\nHint: {clean_hint}" if clean_hint else "")
        raw = self.generate(img, prompt, max_new_tokens=max_new_tokens)
        parsed = parse_text(raw)
        parsed["raw_text"] = raw
        return parsed

    def read_blocks(
        self,
        image: Image.Image,
        *,
        hint: str | None = None,
        max_tokens: int = 3072,
    ) -> dict[str, Any]:
        """Extract ordered page blocks, nested groups, inline pictures, and figures in Task E DSL."""
        clean_hint = _sanitize_vlm_hint(hint)
        prompt = BLOCKS_PROMPT + (f"\nHint: {clean_hint}" if clean_hint else "")
        raw = self.generate(image, prompt, max_new_tokens=max_tokens)
        parsed = parse_blocks(raw)
        return {
            "blocks": parsed["blocks"],
            "groups": parsed["groups"],
            "figures": parsed["figures"],
            "notes": parsed["notes"],
            "got": blocks_to_diga_got(parsed),
            "raw_text": raw,
        }

    def propose_structure(
        self,
        image: Image.Image,
        columns: list[str] | list[dict[str, Any]],
        rows: dict[str, dict[str, Any]] | list[dict[str, Any]] | list[list[str]],
        *,
        row_ids: list[str] | None = None,
        max_tokens: int = 2048,
    ) -> dict[str, Any]:
        """Extract multi-row headers, row roles, and cell/brace spans in Task F structure DSL."""
        prompt = build_structure_prompt(columns, rows, row_ids=row_ids, max_cell_chars=28)
        if len(prompt) > 16000:
            prompt = build_structure_prompt(columns, rows, row_ids=row_ids, max_cell_chars=16)

        if row_ids is not None:
            eff_row_ids: list[str] | None = list(row_ids)
        elif isinstance(rows, dict):
            eff_row_ids = list(rows.keys())
        elif isinstance(rows, list):
            eff_row_ids = [
                str(r.get("id") or f"r{i + 1:03d}") if isinstance(r, dict) else f"r{i + 1:03d}"
                for i, r in enumerate(rows)
            ]
        else:
            eff_row_ids = None

        raw = self.generate(image, prompt, max_new_tokens=max_tokens)
        parsed = parse_structure(raw, columns=columns, row_ids=eff_row_ids)
        parsed["raw_text"] = raw
        return parsed

    def arbitrate_cell(
        self,
        crop: Image.Image,
        candidates: list[str] | None = None,
        *,
        max_new_tokens: int = 64,
    ) -> str:
        """Read a zoomed 350-400 DPI crop of a single disputed cell faithfully."""
        del candidates  # Keep bare Task-D SFT prompt to avoid self-anchoring on prior errors
        c = crop.convert("RGB")
        cw, ch = max(1, c.width), max(1, c.height)
        min_area = 65_536
        scale = 1.0
        if ch < 84:
            scale = max(scale, 84.0 / ch)
        if cw * ch * scale * scale < min_area:
            scale = max(scale, (min_area / float(cw * ch)) ** 0.5)
        if scale > 1.0:
            nw = min(1024, max(64, int(math.ceil(cw * scale))))
            nh = min(512, max(84, int(math.ceil(ch * scale))))
            if nw * nh < min_area:
                if nh < 512:
                    nh = min(512, int(math.ceil(min_area / float(nw))))
                if nw * nh < min_area:
                    nw = min(1024, int(math.ceil(min_area / float(nh))))
            c = c.resize((nw, nh), Image.Resampling.LANCZOS)
        raw = self.generate(
            c,
            ARBITRATE_PROMPT,
            max_new_tokens=max_new_tokens,
            max_pixels=262_144,
            cache_prompt=False,
        )
        # Take first non-empty line cleanly
        for ln in raw.splitlines():
            s = ln.strip()
            if s:
                return s
        return ""

    def to_diga_reading(self, parsed: dict[str, Any]) -> dict[str, Any]:
        method = {
            "reader": "diga-vlm",
            "family": "diga-vlm",
            "model": f"diga-vlm ({self.base_model})",
            "adapter": str(self.adapter_dir) if self.has_adapter else "zero-shot",
        }
        return gft_to_diga_reading(parsed, method)


def merge_lora_adapter(
    adapter_dir: Path | str,
    out_dir: Path | str,
    base_model: str = DEFAULT_BASE_MODEL,
) -> Path:
    """Merge a trained PEFT LoRA adapter into the base model for 2x faster 4-bit/BF16 inference."""
    from peft import PeftModel
    from transformers import AutoModelForImageTextToText, AutoProcessor

    ad = Path(adapter_dir)
    od = Path(out_dir)
    od.mkdir(parents=True, exist_ok=True)
    proc = AutoProcessor.from_pretrained(base_model)
    base = AutoModelForImageTextToText.from_pretrained(base_model, dtype=torch.bfloat16, device_map="cpu")
    merged = PeftModel.from_pretrained(base, str(ad)).merge_and_unload()
    merged.save_pretrained(str(od), safe_serialization=True)
    proc.save_pretrained(str(od))
    return od
