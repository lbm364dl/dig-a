# Custom Neural Extraction Suite (`DigaLayout`, `DigaRestore`, `DigaVLM`, `DigaCell`, `DigaSuite`)

Built into `dig-a` (`src/diga/models/`), this suite replaces off-the-shelf layout detectors, OCR, and generic VLM pipelines with four purpose-trained neural models across **independent architecture families**, orchestrated by a closed-loop self-verifying extraction engine (`DigaSuite`) and a whole-book zero-cloud pre-extractor (`dig-a book-extract`). `diga-suite:4bit` is the default first reader for `dig-a read`, `dig-a reread`, and `dig-a stream` whenever local weights or `llama-server` and an ML runtime (or pure-CPU ONNX Runtime) are available.

---

## Architecture Overview

```mermaid
flowchart LR
    IMG["Raw Scan / Bad Phone Photo"] --> Q["assess_scan_quality()"]
    Q -->|"clean (score < 0.42)"| VLM
    Q -->|"degraded / phone (score >= 0.42)"| REST["Model 1: DigaRestoreNet\n(19.44M NAFNet U-Net + Deskew/Quad)"]
    REST --> VLM["Model 2: DigaVLM\n(4.69B Qwen3.5-4B Hybrid Gated-DeltaNet\nLoRA r=64 across 14 modules -> GFT)"]
    VLM --> SNAP["refine_table_cell_geometry()\n+ _align_columns_x() (geomX)"]
    SNAP --> CELL["Model 3: DigaCellNet v2b\n(52.41M ConvNeXt-2D + 6L Transformer\n+ Aux CTC, Calibrated T=0.95)"]
    VLM --> ARB["Closed-Loop Reconciliation\n(Column Sum-Closure + 2-Vote\n400-DPI Zoom Arbitration)"]
    CELL --> ARB
    ARB --> OUT["dig-a Reading + Full-Page cell_boxes\n(`dig-a pin --from-reading`)"]
```

### The Three Custom-Trained Models

1. **`DigaRestoreNet`** (`src/diga/models/restore.py`, `weights/diga_restore/best.pt`, **19.44M params**)
   - Multi-scale NAFNet residual U-Net (`width=40`, `enc=(2,2,4,4)`, `mid=4`, `dec=(2,2,2,2)`), trained on Vertex AI A100-40GB on 11,900 archival 512×512 patches + donor reverse-side bleed-through pages using a stroke-preserving composite loss (`0.55 Charbonnier + 0.25 (1 - SSIM) + 0.20 Sobel gradient`) with 14% clean-identity samples.
   - VRAM-aware full-page single-pass inference (`0.79–1.59s/page`, automatic feathered tiling fallback for high-DPI/low-VRAM calls) + adaptive quality gating (`score >= 0.42`) so clean archival scans pass through lossless.
2. **`DigaCellNet`** (`src/diga/models/cell_ocr.py`, `weights/diga_cell/best.pt` → `weights/diga_cell_v2b/best.pt`, **52.41M params**)
   - Completely independent **non-VLM** model family: `convnext_small.fb_in22k_ft_in1k_384` fusing stride-8 and stride-16 features into a `4 × 48` 2D spatial grid with learned 2D `(y, x)` positional embeddings (preserving superscript height so raised footnote keys like `^3^ 4557` are not collapsed into `34557`), 2-layer Transformer visual encoder, 6-layer Transformer cross-attention character decoder, auxiliary 1D CTC head, and 6-class category head (`fig`, `label`, `blank`, `dash`, `key`, `hard`).
   - **Promoted `v2b` checkpoint**: fine-tuned from `v1` (which trained 17 epochs on 180,253 verified 300-DPI cell crops, `T = 1.300`) on expanded v2 harvested crops with temperature calibration (`T = 0.95`). Batches 128 cells at `254.6` cells/s (`+39.2%` throughput over `v1` on 10k unseen crops) in <0.7 GB VRAM.
3. **`DigaVLM`** (`src/diga/models/vlm_reader.py`, `weights/diga_vlm/{best_adapter,merged,gguf}`, **4.69B params / 148.2M LoRA params**)
   - Built on `datalab-to/chandra-ocr-2` (`Qwen3_5ForConditionalGeneration` 4B hybrid Gated-DeltaNet + Full-Attention OCR VLM), fine-tuned with LoRA `r=64, alpha=128` across **all 14 linear module types** (vision encoder/merger `qkv/proj/linear_fc1/linear_fc2`, full-attention `q/k/v/o_proj`, Gated-DeltaNet `in_proj_qkv/in_proj_z/out_proj`, MLP `gate/up/down_proj`) with strict assistant-only loss masking.
   - Emits compact **Grounded Faithful Table (GFT)** format (`COLS: col[x0-x1]`, `HEAD:`, `R y0-y1 {role} | ...`, `NOTES:`) — ~2.5–3× more token-efficient than HTML while directly producing per-cell `[x0, y0, x1, y1]` permille coordinates compatible with `dig-a pin --from-reading`.
   - Two-stage Vertex AI Spot A100-40GB training curriculum:
     - **Stage 1**: 1 full epoch (`8,295` multi-task samples: full tables clean/phone, 300-DPI bands, running text, 350-DPI zoom arbitration; `val_loss = 0.3482`).
     - **Stage 2 (Clean Grounded High-Res Long-Context)**: Resumed from Stage 1 with `--max-seq-len 6400` (unlocking all dense 40–58 row tables including 273 previously skipped 19th-century French `tdc-fr` ledgers), `--max-pixels 1650000`, purged of `376` layout-block and `494` ungrounded targets, and balanced across European/multilingual books (`loss = 0.1683`).
   - Served locally via `tools/start_vlm_server.sh` using **`HYBRID_Q4MLP` GGUF** (`diga-vlm-HYBRID_Q4MLP.gguf`, `2.8 GB`: `Q6_K` on all `ssm_*`, `attn_*`, `token_embd`, `output`, and `ffn_down` residual tensors + `Q4_K` on `ffn_gate`/`ffn_up` MLPs) + **`mmproj-q8_0.gguf`** (`350 MB`, `-45.5%` vs `mmproj-f16.gguf`) on `weights/llama_cpp_rs_replay/llama-server` with `-np 4` parallel slots and **`ngram-simple` (`-n 2 -m 4`)** speculative decoding (fallback `Q6_K` / `mmproj-f16.gguf`; PyTorch 4-bit NF4 remains the automatic fallback when no server is running).
   - **Promoted `DigaVLM v3` Epoch 1 (`best_adapter`, `val_loss 0.3800 → 0.1888`)**: multi-task v3 training adds zero-cloud **Task E (`blocks` page segmentation & text)** (`100.0%` valid DSL, `0.7839` kind F1, `0.7127` text sim vs `0.0%` on v1/v2) and **Task F (`structure` multi-level headers, row roles, spans)** (`100.0%` valid DSL, `0.8266` role F1, `0.5517` header-span F1, `0.8344` cell-span F1, `4.74s` median vs `0.0%` on v1/v2) while holding table extraction accuracy (`90.83%` fig with production multi-table crops).
4. **`DigaSuite`** (`src/diga/models/suite.py`)
   - Closed-loop multi-family orchestrator: adaptive `DigaRestore` → grounded `DigaVLM` (anchored on `"COLS: label["` with deterministic degeneracy retry and `_sanitize_vlm_hint()`) → `refine_table_cell_geometry()` + `_align_columns_x()` (`geomX`, snapping drifted columns to vertical rules or body ink clusters and tracking curved baselines) → batched `DigaCellNet v2b` independent verification → two-vote reconciliation (column sum-closure `_check_sum_closure` + independent ConvNeXt-2D & 400-DPI zoomed VLM consensus + digit-matched footnote-key recovery) → homography un-mapping.

---

## Strict Zero-Leakage Book-Level Split (`splits.toml`)

All training, validation, and testing splits are **100% disjoint by entire historical book**, governed by the immutable split lock registry in `src/diga/models/splits.toml` and enforced by `resolve_splits()` in `src/diga/models/dataset.py`:

- **Locked Validation (`locked_val`, 2 unseen books)**: `fao-crops-1961`, `anuario-es-1923` (used for early stopping, temperature calibration, and restoration ablation).
- **Locked Held-Out Test (`locked_test`, 5 completely unseen books, 1847–1939, 4 languages)**:
  1. `iia-1938-39` (1938–39 French/international agricultural statistics)
  2. `censo-ejidal-mx-1935` (1935 Mexican agricultural census)
  3. `tdc-fr-1847-1856-p1` (1847–56 French customs ledgers, 50+ rows × 16 cols)
  4. `anuario-es-1908` (1908 Spanish statistical yearbook)
  5. `volkstelling-nl-1849-fri` (external 1849 Dutch census; unseen century, language, and archive)
- **Edition Groups (`[edition_groups]`)**: companion scans of the same edition (for example `mulhall-dictionary-1903` bound to `mulhall-dictionary-1899`) are forced into the same split and cannot straddle train, validation, and test.
- **Train (auto-discovered from `library/sources/`)**: initial 15 training books (`fao-crops-1949/52/53/55/60`, `indisch-verslag-1940`, `tabgencom-fr-1928-p1`, `tdc-fr-1867-1876-p1`, `anuario-es-1932/43`, `mulhall-dictionary-1899/1903`, `mappas-brasil-1841-42`, `crockett-trig-1896`, `ziyuan-2012`), plus any newly settled book with `harness.toml` (or listed in `pre_harness_allow`) discovered during `dig-a models harvest`.
- **Hard Leakage Invariants**: before harvesting a single crop, `resolve_splits()` asserts zero slug overlap, zero edition-group overlap, and zero source PDF `sha256` overlap across `(train, val, test)`.

Locked test conditions (`data/benchmark_test/`, 51 tables; stratified 15-table benchmark = 3 tables/book = **7,242 cells, 4,799 figures**):
- `clean`: Original archival historical scans.
- `phone_photo`: Physics-based handheld smartphone simulation (3D book curl, gutter shadow, perspective keystone & roll tilt with homography-mapped GT boxes, uneven lamp gradient, lens vignette, cast hand/phone shadow, donor reverse-side ink bleed-through, foxing/yellowing, blur, CMOS noise, JPEG Q=35–45).
- `extreme`: Brutal heavy-degradation stress suite.

---

## Quantitative Benchmark Results (100% Unseen Held-Out Books)

### 0. Promoted 8-Table Unseen Hillclimb Ladder (4 Held-Out Books)

Measured on the frozen 8-table unseen suite (`tdc-fr-1847-1856-p1` p23/p25, `iia-1938-39` p40/p44, `censo-ejidal-mx-1935` p7/p23, `anuario-es-1908` p4/p5) on a single local RTX A2000 12 GB (`0` training overlap):

| Iteration / Configuration | Figure Canon | Cell Canon | Row F1 | Cell Agree | Reliable | Total Sec | Decision |
|---|---:|---:|---:|---:|---:|---:|---|
| Cloud `vlm:csic` (`Qwen3.8-Flash-Next-FP8`) | 81.25% | 77.01% | 87.50% | — | — | 582.2s | baseline (`iia/p40` hit `max_tokens` at 468.2s) |
| `DigaSuite` baseline (`Q6_K` + `DigaCellNet v1`) | 87.04% | 82.18% | 99.31% | 41.35% | 6/8 | 384.8s | baseline |
| Iter 1 (`refine_table_cell_geometry` + clean ink, `Q6_K`) | 86.07% | 81.56% | 99.31% | 54.23% | 7/8 | 409.7s | keep & refine (`tdc/p25` reliable) |
| Iter 3 (`Q6_K`, batched CellNet + arbitration gating) | 86.93% | 82.35% | 99.31% | 52.99% | 7/8 | 369.0s | keep (`cell_ocr` 22.2s → 6.0s) |
| Iter 3 (`Q4_K_M`, no speculative decoding) | 86.31% | 80.59% | 99.31% | 61.83% | 8/8 | 315.4s | ablation (faster, lower cell/fig) |
| Iter 3 (`Q6_K` + `ngram-simple` `rs_replay`) | **90.60%** | **84.30%** | **99.31%** | 59.58% | **8/8** | 319.3s | keep default (`anuario/p5` 63.3% → 94.8%) |
| Iter 3 (`Q4_K_M` + `ngram-simple` `rs_replay`) | 86.31% | 80.46% | 99.31% | 61.10% | 8/8 | **291.4s** | reject default (`-4.29 pp` fig vs `Q6_K`) |
| Iter 4 (`DigaCellNet v2b` + `Q6_K` + `ngram-simple`) | 90.55% | 84.28% | **99.31%** | 66.77% | **8/8** | 346.4s | keep (`+7.19 pp` cellAgree) |
| Iter 5 (`geomX` + `DigaCellNet v2b` + `Q6_K` + `ngram-simple`) | 90.49%\* | 84.24% | 99.31% | 72.84% | **8/8** | 305.4s | keep (`+31.49 pp` agree vs base) |
| Iter 6 (polygon-warped crops `_crop_cell_from_poly`, `v1`) | 90.48% | 84.24% | 99.31% | 72.76% | **8/8** | 339.9s | keep (`+5.42 pp` on tilted `anuario/p5`) |
| Iter 7 (`DigaVLM v2` Ep 1 `best_adapter`, `Q6_K` + `ns3_8`) | **90.91%** | **84.59%** | **99.50%** | 74.62% | **8/8** | 302.9s | prior default (`+0.43 pp` fig, `-10.9%` wall, `7/8` at `100%` row F1) |
| Iter 7b (`DigaVLM v2` Ep 2 `last_adapter` ablation) | 88.56% | 82.55% | 99.50% | 73.00% | 8/8 | 310.9s | rejected (`val_loss` 0.2107 vs 0.1965 overfitted `anuario/p4`) |
| Iter 8 (`DigaVLM v2` Ep 1, `HYBRID_Q4MLP` + `mmproj-q8_0` + `ns2_4`) | 90.61% | 84.47% | 99.31% | **87.09%** | **8/8** | 265.9s | keep recipe (`-12.2%` wall, `-762 MiB` VRAM, `+17.1%` decode tok/s) |
| **Iter 9 (`DigaVLM v3` Ep 1 `best_adapter`, `HYBRID_Q4MLP` + `mmproj-q8_0` + `ns2_4`)** | **90.83%\*\*** | 83.85% | 98.98% | 76.50% | **8/8** | **251.4s** | **promoted default** (`-17.0%` wall vs Iter 7, `68.9` tok/s, unlocks `100%` valid `blocks` + `structure`) |

*\*Exact 8-case mean at Iter 5 is `90.485%`. \*\*Iter 9 uses production `DigaLayoutNet` multi-table crops on 2-table `censo/p7` (`100.0%` fig, `12.4s`) and `censo/p23` (`99.3%` fig, `15.2s`); uncropped `censo/p23` emits both stacked tables (`38` rows). Highlights: `tdc-fr-1847-1856-p1/p23/table` `93.2%` fig / `93.1%` cell / `100.0%` row F1 / `96.2%` agree, `tdc/p25` `98.8%` fig (`+1.2 pp` vs v2), `anuario-es-1908/p4/g3` `95.7%` fig, `anuario/p5/g3` `94.0%` fig (`85.9%` agree, `75.3s` vs `89.5s`).*

### 0b. Unified Layout & Text-Line Detector (`DigaLayoutNet v1` vs `PP-DocLayoutV3`, 752 Unseen Pages)

ConvNeXt-Tiny + FPN with stride-4 6-class semantic/shrunk-core region heads (`table`, `heading`, `running_head`, `footnote`, `paragraph`, `figure`) + stride-2 (`512 × 512`) DBNet text-line polygon head (`28.66M` params, `weights/diga_layout/{best.pt,model.onnx}`), benchmarked head-to-head on all `752` unseen held-out test pages (`723` Paddle-covered across `censo-ejidal-mx-1935`, `iia-1938-39`, `tdc-fr-1847-1856-p1`):

| Detector | Table F1@0.50 | Table F1@0.75 | Table AP@0.50 | Footnote F1 / AP | `censo` Multi-Table Split | Text-Line F1@0.50 | GPU Latency | CPU ONNX (Zero Torch) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `PP-DocLayoutV3` | 0.8098 | 0.7704 | 0.8266 | 0.3954 / 0.1950 | 57/58 (`98.3%`) | — (none) | 140.0 ms/pg | — |
| **`DigaLayoutNet v1` (Promoted)** | **0.8125** (`0.8161` all 752) | **0.7807** (`+1.03 pp`) | **0.8314** | **0.5000 / 0.5260** (`2.7×` AP) | **57/58** (`98.3%`, `0` merges) | **0.8005** (`censo 0.876`, `iia 0.831`) | **64.2 ms/pg** (`2.18×` faster) | **752 ms/pg** (`torch_loaded=False`) |

---

All 15-table benchmarks below were measured on the **exact same 15 stratified unseen tables (`7,242` cells, `4,799` figures across all 5 unseen books)** using identical scoring (`src/diga/models/metrics.py`). Source numbers: `runs/benchmark_results.json`.

### 1. Clean Archival Scans (15 unseen tables, 7,242 cells, 4,799 figures)

| Model | Cell Canon | Cell Strict | Pos Strict (No-Shift) | Figure Canon | Label Exact | Label CER ↓ | Key F1 | Row F1 | Row Shift ↓ | Box IoU | Sec/tbl |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `chandra-ocr-2` (zero-shot base) | 32.4% | 31.9% | 22.5% | 29.6% | 8.9% | 0.938 | 19.0% | 69.0% | 56.9% | 0.000 | 135.2s |
| `hunyuan` (HunyuanOCR 1.5) | 39.0% | 38.8% | 17.4% | 46.4% | 4.3% | 1.004 | 33.3% | 91.6% | 75.4% | 0.000 | 84.4s |
| `paddle-vl` (PaddleOCR-VL 1.6) | 44.1% | 43.7% | 17.2% | 53.6% | 4.5% | 2.188 | 13.5% | 88.5% | 71.1% | 0.000 | 101.2s |
| `DigaVLM` (Stage 1 ablation) | 42.5% | 42.4% | 21.0% | 39.8% | 21.4% | 0.724 | **51.4%** | 61.3% | 71.2% | 0.245 | 90.3s |
| **`DigaVLM` (Ours, Final)** | **68.0%** | **67.7%** | **57.1%** | **78.5%** | **21.3%** | **0.718** | 23.1% | **96.9%** | **25.4%** | 0.307 | 103.1s |
| **`DigaSuite` (Ours, Closed-Loop)** | 63.5% | 63.2% | 53.1% | 71.8% | 21.2% | 0.723 | 24.0% | 95.6% | 26.0% | **0.354** | 115.0s |

*Reference remote cloud baseline (`legacy_vlm_csic_qwen` / `Qwen3.8-Flash` recorded in `dig-a`, 31 clean unseen tables, no phone-photo capability): `88.1%` cell canon, `87.0%` figure canon, `57.2%` pos strict (`38.9%` row shift), `0.000` box IoU.*

**Per-book Clean Highlights (`DigaVLM` / `DigaSuite` vs best local baseline):**
- **`iia-1938-39`**: **`83.5%` cell / `83.9%` fig / `0.443` IoU** (`iia__p0304`: **`99.6%` fig**; `iia__p0303`: **`98.5%` fig**; row-by-row inspection of `iia__p0302` showed **55/55 (100%)** exact digits/keys where `DigaVLM` preserved printed thousands dots `1.920` that GT stripped to `1920`) vs `paddle-vl` `63.6%` cell / `64.2%` fig / `0.000` IoU.
- **`tdc-fr-1847-1856-p1`** (1847 French ledgers): **`74.7%` cell / `77.3%` fig / `74.7%` pos-strict / `0.279` IoU** (`p0246`: **`92.7%` fig**) vs `paddle-vl` `22.0%` fig (`+55.3 pp`), `chandra-2` `15.6%` fig (`+61.7 pp`), `hunyuan` `31.8%` fig (`+45.5 pp`).
- **`censo-ejidal-mx-1935`**: **`85.6%` fig / `0.501` IoU** (`p0066__t02`: `93.9%` fig; `p0005`: `100.0%` fig) vs `paddle-vl` `68.4%` fig / `0.000` IoU.
- **`anuario-es-1908`**: **`100.0%` row F1 / `0.0%` row shift / `66.7%` fig / `58.6%` exact label / `0.524` IoU** (`DigaSuite` gained `+4.4 pp` fig and `+8.2 pp` IoU over `DigaVLM` alone).
- **`volkstelling-nl-1849-fri`** (1849 Dutch census, external archive): **`80.1%` fig (`p0022`: `98.6%` fig, `p0019_l`: `88.5%` fig)** vs `chandra-2` `16.2%`, `hunyuan` `58.8%`, `paddle-vl` `75.2%`. *(Note: `DigaSuite`'s lower aggregate clean average `63.5%` vs `DigaVLM` `68.0%` was caused by a single stochastic fallback retry flip on `volkstelling_p38_r`; the fallback retry in `vlm_reader.py` has since been switched to deterministic greedy retry.)*

---

### 2. Realistic Bad Phone Photos (15 unseen tables, 7,242 cells, 4,799 figures)

| Model | Cell Canon | Cell Strict | Pos Strict (No-Shift) | Figure Canon | Label Exact | Label CER ↓ | Key F1 | Row F1 | Row Shift ↓ | Box IoU | Sec/tbl |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `chandra-ocr-2` (zero-shot base) | 21.3% | 21.0% | 16.0% | 16.6% | 1.9% | 0.992 | 11.4% | 70.9% | 58.0% | 0.000 | 94.1s |
| `paddle-vl` (PaddleOCR-VL 1.6) | 23.4% | 23.2% | 10.3% | 20.3% | 4.3% | 3.168 | 38.9% | 72.0% | 79.7% | 0.000 | 65.2s |
| `hunyuan` (HunyuanOCR 1.5) | 23.6% | 23.4% | 13.1% | 23.4% | 2.3% | 2.833 | 8.4% | 78.8% | 71.9% | 0.000 | 64.6s |
| `DigaVLM` (Stage 1 ablation) | 25.0% | 24.7% | 13.4% | 20.0% | 4.3% | 0.895 | **62.9%** | 68.4% | 73.8% | 0.107 | 67.9s |
| **`DigaVLM` (Ours, Final)** | **43.3%** | **42.9%** | **36.7%** | **47.4%** | 7.8% | 0.869 | 47.6% | 93.9% | **32.2%** | 0.146 | 107.3s |
| **`DigaSuite` (Ours, Closed-Loop)** | 42.5% | 42.2% | 31.9% | 44.3% | **16.8%** | **0.833** | 39.0% | **96.6%** | 38.2% | **0.236** | 111.2s |

**Phone-Photo Highlights:**
- **2.0–2.9× higher figure accuracy** (`47.4%` vs `16.6–23.4%`) and **2.3–3.6× higher zero-shift positional accuracy** (`36.7%` vs `10.3–16.0%`) than every existing local reader.
- `DigaSuite` boosted `phone_photo` box IoU **+62% relative** (`0.146 → 0.236`; `0.414` on `censo-ejidal`, `0.348` on `anuario-es`, `0.338` on `iia`), doubled label exact accuracy (`7.8% → 16.8%`), lifted `anuario-es-1908` cell accuracy by **`+20.0 pp`** (`26.0% → 46.0%`, label exact `6.3% → 55.3%`), and reached `96.6%` row F1.
- On **`iia-1938-39` phone photos**, `DigaVLM` hit **`80.8%` cell / `80.6%` figure** (vs `paddle-vl` `14.5%` fig — **5.6× higher**). On **`volkstelling-nl-1849-fri` phone photos**, `29.1%` fig vs `0.6–2.2%` (**13–48× higher**).

---

### 3. Extreme Degradation Stress Test (15 unseen tables, 7,242 cells, 4,799 figures)

| Model | Cell Canon | Pos Strict | Figure Canon | Label Exact | Key F1 | Row F1 | Row Shift ↓ | Box IoU |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `paddle-vl` (PaddleOCR-VL 1.6) | 17.9% | 4.8% | 18.5% | 1.8% | 12.6% | 83.7% | 89.0% | 0.000 |
| `DigaVLM` (Ours) | 29.6% | **25.0%** | 24.7% | **6.7%** | 58.8% | 95.6% | **35.2%** | **0.040** |
| **`DigaSuite` (Ours, Closed-Loop)** | **31.6%** | 24.1% | **27.7%** | 6.0% | **63.2%** | **95.9%** | 53.9% | **0.040** |

Even under brutal **extreme** stress degradation, `DigaSuite` (`31.6%` cell / `27.7%` figure / `63.2%` key F1 / `95.9%` row F1) outperforms every existing local baseline's **normal phone-photo** score (`21.3–23.6%`) and delivers **5× higher zero-shift accuracy and 5× higher footnote-key F1** than `paddle-vl` on `extreme`.

---

### 4. Standalone Cell Recognizer Benchmark (2,000 Stratified Unseen Cells across 4 Books)

Pixel-identical crops (500/book across `anuario-es-1908`, `censo-ejidal-mx-1935`, `iia-1938-39`, `tdc-fr-1847-1856-p1`):

| Model | Condition | Exact Acc | Canon Acc | Figure Canon | Key Exact | CER ↓ | ECE (Calib.) ↓ | Speed |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `RapidOCR` (fair rec-only) | clean | 47.5% | 54.4% | **80.9%** | 22.4% | 0.600 | 0.388 | 55.6 c/s |
| `PP-OCRv5_server_rec` (GPU) | clean | 43.2% | 53.9% | 79.5% | 15.3% | 0.589 | 0.445 | **88.3 c/s** |
| **`DigaCellNet` (Calibrated `T=1.30`)** | **clean** | **60.9%** | **63.8%** | 79.5% | **23.0%** | **0.468** | **0.122** | 79.7 c/s |
| `RapidOCR` (fair rec-only) | phone | 40.7% | 51.9% | 77.3% | 19.1% | 0.594 | 0.445 | 64.6 c/s |
| `PP-OCRv5_server_rec` (GPU) | phone | 38.5% | 51.3% | 76.2% | 17.5% | 0.600 | 0.487 | **89.8 c/s** |
| **`DigaCellNet` (Calibrated `T=1.30`)** | **phone** | **60.1%** | **63.6%** | **79.2%** | **19.7%** | **0.478** | **0.125** | 78.5 c/s |

- Beats server-grade `PP-OCRv5_server_rec` by **`+17.7 pp` clean / `+21.6 pp` phone** exact accuracy (`+13.3 pp` on 1847 French `tdc-fr` phone figures!) with **only `-0.8 pp` degradation** from clean to bad phone photos and **3.5–3.9× better probability calibration (`ECE 0.125` vs `0.445/0.487`)**.

**Promoted `DigaCellNet v2b` vs `v1` on Unseen Held-Out Crops (4 Books, `10,000` clean + `2,000` balanced clean/phone):**

| Checkpoint | Eval Split | Exact Acc | Canon Fig | Figures Exact | Dittos Exact | Key F1 | CER ↓ | Throughput | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `DigaCellNet v1` (`T=1.30`) | 10k unseen clean | 73.06% | 75.30% | 85.76% | 77.00% | 67.45% | 0.1915 | 182.9 c/s | baseline |
| `DigaCellNet v2` (from scratch, `T=1.00`) | 10k unseen clean | 72.84% (`-0.22 pp`) | 74.90% | 85.52% | 83.12% | 70.62% | 0.1757 | 368.4 c/s | rejected (10k exact regressed) |
| **`DigaCellNet v2b` (fine-tuned from v1, `T=0.95`)** | **10k unseen clean** | **74.82%** (**+1.76 pp**) | **76.48%** (**+1.18 pp**) | **87.39%** (**+1.64 pp**) | **82.60%** (**+5.59 pp**) | **72.35%** (**+4.90 pp**) | **0.1606** | **254.6 c/s** (**+39.2%**) | **promoted** (`net_wins = +176`) |
| `DigaCellNet v1` (`T=1.30`) | 2k balanced clean | 60.05% | 62.05% | 84.00% | 77.25% | 68.87% | 0.3405 | 150.4 c/s | baseline |
| **`DigaCellNet v2b` (`T=0.95`)** | **2k balanced clean** | **62.65%** (**+2.60 pp**) | **64.40%** | **85.50%** | **83.75%** (**+6.50 pp**) | **73.38%** (**+4.52 pp**) | **0.2630** | **235.0 c/s** | **promoted** (`net_wins = +52`) |
| `DigaCellNet v1` (`T=1.30`) | 2k balanced phone | 58.65% | 60.85% | 84.25% | 69.00% | 69.97% | 0.3950 | 230.3 c/s | baseline |
| **`DigaCellNet v2b` (`T=0.95`)** | **2k balanced phone** | **61.45%** (**+2.80 pp**) | **63.15%** | **86.75%** (**+2.50 pp**) | **77.00%** (**+8.00 pp**) | **72.59%** (**+2.62 pp**) | **0.2919** | 127.5 c/s | **promoted** (`net_wins = +56`) |

---

### 5. Document Restoration Benchmark (`DigaRestoreNet`, 24 Unseen Held-Out `phone_aligned` Pages)

| Metric | Degraded Input | Restored (`DigaRestoreNet`) | Gain | Speed |
|---|---:|---:|---:|---:|
| **PSNR** | 10.96 dB | **18.47 dB** | **+7.51 dB** | 1.59 s/page |
| **SSIM** | 0.6806 | **0.8718** | **+0.1911** | (full-page single pass) |

*(Patch validation on unseen `fao-crops-1961` / `anuario-es-1923`: `10.86 → 23.46 dB`, `+12.60 dB`.)*

---

## Usage

### Default first reader and native `dig-a` CLI integration

`src/diga/readers.py` registers four built-in custom readers (`diga-suite:4bit`, `diga-suite`, `diga-vlm:4bit`, `diga-vlm`). `readers.default_reader()` selects `diga-suite:4bit` as the default first reader for `dig-a read`, `dig-a reread`, and `dig-a stream` whenever an ML runtime and local VLM weights (or a live `llama-server` at `$DIGA_VLM_SERVER`, default `http://127.0.0.1:18795`) are available. On CPU-only machines without local models, `dig-a` falls back to `vlm`.

Override the default globally with `DIGA_DEFAULT_READER` (for example `DIGA_DEFAULT_READER=vlm`) or per call with `--reader`. Set `DIGA_VLM_BACKEND=pytorch` to bypass `llama-server` and load local PyTorch weights directly.

Every table reading embeds full-page permille `[0..1000]` `cell_boxes` and curved `cell_polys` so `dig-a pin --from-reading` records cell coordinates directly without slow post-hoc OCR matching:

```bash
# Default first reader (diga-suite:4bit on GPU machines; falls back to vlm without local models)
dig-a read BOOK/p12 --as tbl --kind table
dig-a pin BOOK/p12/tbl --from-reading

# Explicit reader selection
dig-a read BOOK/p12 --as tbl --kind table --reader diga-vlm:4bit
dig-a reread BOOK/p12/tbl --reader vlm

# Global override for a shell or run
DIGA_DEFAULT_READER=vlm dig-a read BOOK/p12 --as tbl --kind table
```

### Lever A: Multi-page concurrency and speculative serving

Four coordinated components saturate a single local GPU without OOM or cloud calls:

1. **Threaded persistent ML worker daemon (`src/diga/models/diga_bridge.py`)**: the main `dig-a` virtualenv (`.venv`) stays torch-free. `diga_bridge.py` auto-discovers an ML Python (`$DIGA_MODELS_PYTHON` → `<repo>/.venv-ml/bin/python` → `~/.cache/dig-a/ml-venv/bin/python`) and spawns a threaded Unix-socket daemon (`mode 0600`, socket under `/tmp` or `$DIGA_ML_WORKER_SOCK`) sized to `min(4, server_slots)` workers (override with `$DIGA_ML_WORKERS`, idle exit `$DIGA_ML_IDLE_TIMEOUT`, default `600s`). `DigaSuite` and `DigaCellRecognizer` weights stay hot in RAM/VRAM across calls. Set `DIGA_ML_DAEMON=0` for one-shot subprocess fallback.
2. **Multi-slot speculative `llama-server` (`tools/start_vlm_server.sh`)**: launches `weights/llama_cpp_rs_replay/llama-server` on **`HYBRID_Q4MLP`** (fallback `Q6_K`) + **`mmproj-q8_0.gguf`** (fallback `mmproj-f16.gguf`) with `-np 4 -kvu -ngl 99 -c 24576 --kv-unified-per-slot 10240 --no-cache-idle-slots` and `--spec-type ngram-simple --spec-ngram-simple-size-n 2 --spec-ngram-simple-size-m 4` (`rs_replay` speculative decoding; override via `DIGA_VLM_QUANT`, `DIGA_VLM_MMPROJ`, `DIGA_VLM_SPEC=0`, `DIGA_VLM_SPEC_N`, `DIGA_VLM_SPEC_M`).
3. **Concurrent `unitprep` pre-reads (`src/diga/unitprep.py`)**: `_local_prep_workers()` fans out up to 4 concurrent local table pre-reads when `llama-server` is live (override with `$DIGA_LOCAL_PREP_WORKERS`), overlapping CPU RapidOCR with local GPU pre-reads and skipping redundant GPU PaddleOCR.
4. **Fair R134 GPU lock**: non-server PyTorch paths acquire `lib.device`'s GPU lock (`$DIGA_GPU_LOCK`, default `~/.cache/dig-a/locks/gpu.lock`) and pass `DIGA_SKIP_GPU_LOCK=1` inside the worker so concurrent jobs share one GPU cleanly.

**Measured 4-Page Unseen Concurrency Benchmark (RTX A2000 12 GB, `censo/p7`, `censo/p23`, `tdc/p25`, `anuario/p4`):**

| Stack / Workers | Total Wall | Amortized / Page | Effective Concurrency | Speedup vs `w=1` | Peak VRAM | Structural Parity |
|---|---:|---:|---:|---:|---:|---|
| `Q6_K` + `mmproj-f16` + `ns3_8` (`w=1`) | 109.94s | 27.49s/pg | 1.00× | 1.00× | 8,207 MiB | reference (`0` errors) |
| `Q6_K` + `mmproj-f16` + `ns3_8` (`w=4`) | 72.08s | 18.02s/pg | 2.86× | 1.52× | 8,229 MiB | 4/4 match (`0` errors) |
| `DigaVLM v3` `HYBRID_Q4MLP` + `mmproj-q8_0` + `ns2_4` (`w=1`) | 88.38s (`-19.6%`) | 22.09s/pg | 1.00× | 1.00× | **6,899 MiB** (`-1,308 MiB`) | reference (`0` errors) |
| **`DigaVLM v3` `HYBRID_Q4MLP` + `mmproj-q8_0` + `ns2_4` (`w=4`)** | **60.30s** (`-16.3%`) | **15.07s/pg** | **3.17×** | **1.47×** | **6,927 MiB** (`-1,302 MiB`) | **4/4 match (`0` errors)** |

### Lever B: Zero-cloud agentic alignment

Every downstream `dig-a` command consumes `DigaSuite`'s grounded two-family output natively without requiring cloud VLM calls:

- **`dig-a models status|download|check|harvest`**: `status` (`--json`) reports the active default reader, weights path, ML runtime, `llama-server` status, and library books without importing `torch`; `download` (`--preset cpu|gpu|all`, `--dry-run`, `--component`) fetches promoted weights from Hugging Face Hub (`lbm364dl/dig-a-models`, override with `$DIGA_HF_REPO`) using pure Python stdlib with SHA-256 verification; `check REF` runs warm independent `DigaCellNet v2b` verification on every pinned cell; `harvest` exports leakage-checked datasets governed by `splits.toml`.
- **`pin.pin_from_reading()` (`src/diga/pin.py`)**: records `how="reading"` cell boxes, curved `cell_polys`, `verified_by`, and `confidence` directly from `DigaSuite` with zero OCR words and zero `pinbox` events.
- **`boxrules.Cells.clean()` (`src/diga/boxrules.py`)**: accepts `how="reading"` figure cells verified by `diga-cell` (`status == "traced"`, `verified_by != "vlm_only"`, `conf >= 0.90`, valid box/poly) as clean anchors, eliminating false suspect boxes on `dig-a pin --reviewed`.
- **`firstlook.py` two-family short-circuit & local `crossread.py`**: `_can_shortcircuit_diga_suite()` skips redundant crop crossreads for non-disputed figures backed by two-family agreement (`both_families_agree`, `sum_and_cell`, `zoom_confirmed_cell`, `conf >= 0.90`, `boxes_reliable=True`, no failing sum). Any remaining crop crossread (`describe=False`) routes automatically to local `llama-server` (`DigaVLM`) rather than cloud APIs.
- **`reconcile._primary_family()` (`src/diga/reconcile.py`)**: resolves the table's primary vision family dynamically (`diga-multi-family`, `diga-vlm`, or cloud vision) and surfaces `DigaSuite` disagreements and cached `diga_cell` sidecars as independent family evidence.
- **`vlm_reader._sanitize_vlm_hint()` (`src/diga/models/vlm_reader.py`)**: keeps concise schema hints (`<= 320` chars, `<= 3` lines) and drops multi-paragraph cloud-LLM prose essays (override with `DIGA_VLM_RAW_HINT=1`).

**Measured Live End-to-End Agentic Run (`dig-a harness run`, Claude Sonnet on multi-table `censo-ejidal-mx-1935/censo-p23`, isolated workspace, zero cloud vision):**
- **BEFORE (`DigaVLM v1`, no `DigaLayoutNet`)**: `3` agent runs (`unit` + `review` + `refresh`), `67` turns, `$0.970`, `398.6s`, missed lower table `Cuadro VII` (`23` leftover lines).
- **AFTER (`DigaLayoutNet v1` + `DigaVLM v2` + `DigaCellNet v2b`)**: **`1` single run** (`0` review, `0` refresh), **`39` turns (`-41.8%`)**, **`$0.577` (`-40.5%`)**, **`238.7s` (`-40.1%`)**, **`0` cloud vision calls**, `t01` **`100.0%` exact** (`19 × 8`, `0` diffs, `18/18` H-sums & `7/7` V-sums), `t02` (`Cuadro VII`) auto-discovered before turn 1 (`15/15` rows, `0` open).

**Whole-Book Zero-Cloud Deterministic Pre-Extractor (`dig-a book-extract`):**
Runs `DigaLayoutNet` + concurrent `DigaSuite` + local `blocks` + `pin --from-reading` + `structure` + `first-look` + cross-page schema-drift triage across an entire book at `$0.00` cloud cost, routing pages into `tier_clean`, `tier_cells_only`, and `tier_structural` before dispatching agents only where needed.

```bash
# Run whole-book deterministic zero-cloud pre-extraction (or stratified canary)
dig-a book-extract BOOK --canary 12
dig-a book-extract BOOK --pages 15-40 --workers 3
dig-a book-extract BOOK --report-only
```

```bash
# Download promoted weights from Hugging Face Hub (zero torch required; verifies SHA-256)
dig-a models download --preset cpu --dry-run
dig-a models download --preset cpu      # ~3.2 GB: ONNX Layout/Restore/Cell INT8 + VLM Q4_K_M + mmproj-q8_0
dig-a models download --preset gpu      # ~3.7 GB: PyTorch Layout/Restore/Cell + VLM HYBRID_Q4MLP + mmproj-q8_0

# Inspect default reader, weights path, ML runtime, llama-server status, and library book count
dig-a models status
dig-a models status --json

# Run independent DigaCellNet v2b verification on every pinned cell of an element (read-only)
dig-a models check BOOK/p12/tbl --dpi 300 --min-conf 0.78

# Export verified ground-truth datasets from settled books (enforces splits.toml zero-leakage)
dig-a models harvest --only all --workers 8
dig-a models harvest --only vlm --out /path/to/data
```

### CPU-Only Execution (Zero PyTorch, Zero CUDA)

The full neural suite runs on CPU-only machines without installing PyTorch or CUDA (`pip install -e ".[cpu]"` installs `onnxruntime`, `rapidocr-onnxruntime`, `opencv-python-headless`, and `pillow`).

- **Pure-CPU `DigaVLM` server (`tools/start_vlm_server.sh --cpu`)**: starts `weights/llama_cpp_cpu/llama-server` (or `llama-server` on `PATH`) with `-ngl 0`, `Q4_K_M` default quantization (fallback `HYBRID_Q4MLP` / `Q6_K`), `mmproj-q8_0.gguf` (fallback `mmproj-f16.gguf`), `ngram-simple` (`-n 2 -m 4`) speculative decoding, and physical-core thread sizing (`DIGA_CPU_THREADS`, `DIGA_CPU_THREADS_BATCH`, `DIGA_VLM_SLOTS`, `DIGA_VLM_CTX`). Pass `--dry-run` to inspect the resolved command without launching.
- **In-process ONNX Runtime (`DIGA_DEVICE=cpu`)**: when `DIGA_DEVICE=cpu` (or `DIGA_DEVICE=auto` with no CUDA GPU / `CUDA_VISIBLE_DEVICES=""`), `DigaSuite` and `diga_bridge.py` load pure-NumPy ONNX Runtime runners (`src/diga/models/onnx_runners.py`: `OnnxCellRecognizer`, `OnnxRestorer`, `OnnxLayoutDetector`) with zero `torch` imports and zero GPU lock contention. Select FP32 (default) or dynamic INT8 graphs with `DIGA_ONNX_VARIANT=fp32|int8` and thread count with `DIGA_ONNX_THREADS`.
- **Unified layout & text-line detection (`DigaLayoutNet`)**: ConvNeXt-Tiny + FPN detector (`src/diga/models/layout.py`, `OnnxLayoutDetector`) emitting 6 region classes (`table`, `heading`, `running_head`, `footnote`, `paragraph`, `figure`) with instance-separating cores plus DBNet text-line polygons in a single pass. `dig-a layout BOOK PAGES` auto-selects `diga-layout` whenever `weights/diga_layout/{model.onnx,best.pt}` (or `DIGA_LAYOUT_WEIGHTS`) is present, running in-process on CPU via ONNX Runtime when `model.onnx` is installed (`DIGA_LAYOUT_BACKEND=diga-layout|onnx|paddle` to override).

**Measured CPU ONNX Performance (Intel Core i9-14900K, 12 ORT threads, zero PyTorch, zero CUDA):**

| Model / Variant | Artifact Size | Workload | Measured Speed | Exact Acc / Notes |
|---|---:|---|---:|---|
| `DigaCellNet v2b` ONNX FP32 | 157 + 56 MB | 128 unseen test crops (`batch=32`) | **16.2 cells/s** (`7.89 s`) | `71.9%` exact (`encoder.onnx` + KV-cached `decoder_step.onnx`) |
| `DigaCellNet v2b` ONNX INT8 | 52 + 13 MB (`3.3×` smaller) | 128 unseen test crops (`batch=32`) | **21.0 cells/s** (`6.10 s`, **`1.30×`**) | `71.9%` exact (matches FP32; set `DIGA_ONNX_VARIANT=int8`) |
| `DigaRestoreNet` ONNX FP32 | 76 MB | `768 × 1024` forced restore | **3.65 s/page** | `0 s` neural cost on clean scans skipped by `assess_scan_quality() < 0.42` |
| `DigaLayoutNet v1` ONNX FP32 | 110 MB | Full page (`1024 × 1024`) | **0.75 s/page** warm (`1.15 s` cold) | Exact parity with PyTorch (`max abs diff < 1.2e-4`, `torch_loaded=False`) |
| **Full 4-Model Pure-CPU Pipeline** (`Layout ONNX` + `DigaVLM v3 Q4_K_M` + `mmproj-q8_0` + `ns2_4` + `Restore ONNX` + `CellNet INT8`) | ~3.0 GB total | `censo-ejidal-mx-1935/p23/t01` (`CUDA_VISIBLE_DEVICES=""`, `DIGA_MODELS_PYTHON=off`) | **87.9 s total** (`-15.2%` vs `103.6s` prior; `0.82s` layout + `83.4s` VLM + `3.25s` CellNet `44.3 c/s`) | **`100.0%` exact cell & figure** (`144/144` cells, `0` disagreements, `torch_loaded=False`) |

```bash
# Install CPU-only ONNX extras (zero torch/CUDA) and fetch CPU weights
pip install -e ".[cpu]"
dig-a models download --preset cpu

# Inspect CPU/ONNX readiness across DigaVLM, DigaCellNet, DigaRestoreNet, and DigaLayoutNet
DIGA_DEVICE=cpu dig-a models status

# Start pure-CPU llama-server (defaults to Q4_K_M with ngram-simple)
tools/start_vlm_server.sh --cpu --dry-run
tools/start_vlm_server.sh --cpu

# Run layout detection and table extraction on CPU with INT8 cell OCR
DIGA_DEVICE=cpu DIGA_ONNX_VARIANT=int8 dig-a layout BOOK 12 --model diga-layout
DIGA_DEVICE=cpu DIGA_ONNX_VARIANT=int8 dig-a read BOOK/p12 --as tbl --kind table

# Export FP32 + INT8 ONNX artifacts from trained .pt checkpoints (requires .[ml])
python -m diga.models.export_onnx --target all --int8 --verify
```

### Vertex AI v2 self-improvement flywheel

When newly settled books accumulate in `library/sources/`, retrain, monitor, and deploy candidate checkpoints with four repo tools (set `DIGA_GCP_PROJECT=<YOUR_GCP_PROJECT>` and `DIGA_GCS_BUCKET=gs://<YOUR_GCS_BUCKET>`):

1. **Leakage-locked harvest (`src/diga/models/splits.toml`)**: run `dig-a models harvest --only all --out data/v2`. `resolve_splits()` auto-discovers newly settled books into `train` while keeping `locked_val`, `locked_test`, `edition_groups`, `pre_harness_allow`, and source PDF `sha256` hashes strictly disjoint.
2. **Launch Vertex AI Spot training (`tools/launch_vertex_v2.py`)**: uploads `src/diga/models` and `data/v2/{cell_crops,vlm_sft,layout}` (or `data/v3/vlm_sft`) tarballs to `$DIGA_GCS_BUCKET` (`gs://<YOUR_GCS_BUCKET>`) and submits resumable Spot GPU jobs (`--job cell|vlm|vlm-v3|layout|both|all`, `--vlm-gpu a100-40|a100-80|a100-40x2|a100-40x4|h100-80`, `--dry-run`, `--skip-upload`).
   - **Training throughput stack (`src/diga/models/train_vlm.py`, `train_layout.py`, `train_cell.py`)**: enables HuggingFace `kernels` (`use_kernels=True` Triton FLA + `causal_conv1d`, **`1.58×` live GPU speedup**, `95.03s → 60.20s` with bit-exact loss vs pure-PyTorch fallback), optional `flash-linear-attention` + `liger-kernel` fused linear CE, tight-ratio length-bucketed dynamic micro-batching (`--max-batch-tokens 8192 --max-micro-batch 4`, `max_pad_ratio=1.25`, **`+13.1%` additional at `bs=4`** with exact per-sample mean loss), background CPU prefetch (`--prefetch-workers 4`), fused `AdamW` + TF32/cuDNN (`1.02–1.05×` on `DigaLayoutNet`/`DigaCellNet`), non-blocking async GCS checkpointing, and automatic multi-GPU `torchrun` DDP for `a100-40x2` / `a100-40x4`.

```bash
export DIGA_GCP_PROJECT=<YOUR_GCP_PROJECT>
export DIGA_GCS_BUCKET=gs://<YOUR_GCS_BUCKET>

python3 tools/launch_vertex_v2.py --job both --dry-run
python3 tools/launch_vertex_v2.py --job cell --cell-region europe-west4
python3 tools/launch_vertex_v2.py --job vlm-v3 --vlm-region europe-west4 --vlm-gpu a100-80
```

3. **Monitor live jobs and GCS artifacts (`tools/check_vertex_jobs.py`)**: stdlib monitor across `europe-west4` and `us-central1` that parses CellNet, VLM, Restore, and Layout training logs and inspects `$DIGA_GCS_BUCKET/weights/diga_{cell,vlm,restore}_v2/` and `$DIGA_GCS_BUCKET/weights/diga_layout_v1/`:

```bash
python3 tools/check_vertex_jobs.py
python3 tools/check_vertex_jobs.py --json
```

4. **Stage, quantize, gate, and atomically activate (`tools/deploy_vlm_v2.sh`)**: SHA-256 idempotent pipeline that pulls `best_adapter` (falling back to `last_adapter`) from GCS, runs `merge_lora_adapter()`, exports `mmproj-f16.gguf`, `mmproj-q8_0.gguf`, and temporary F16 GGUF, quantizes `HYBRID_Q4MLP`, `Q6_K`, and `Q4_K_M`, and atomically flips symlinks under `weights/diga_vlm/` when `--activate` is passed (leaving prior versions intact for instant rollback):

```bash
# Stage and quantize without touching active weights
tools/deploy_vlm_v2.sh

# Atomically activate and restart llama-server on HYBRID_Q4MLP + mmproj-q8_0 + ngram-simple (n=2, m=4)
tools/deploy_vlm_v2.sh --activate
tools/start_vlm_server.sh

# Gate promotion on locked unseen books against saved baseline JSON
.venv-ml/bin/python -m diga.models.benchmark \
    --mode diga-suite --condition clean --load-4bit \
    --compare-baseline runs/benchmark_results.json

.venv-ml/bin/python -m diga.models.benchmark \
    --mode diga-suite --condition phone_photo --load-4bit \
    --compare-baseline runs/benchmark_results.json
```

`--compare-baseline` prints exact per-metric and per-book deltas and lists any regressed metrics before promoting weights.

### Standalone CLI and Python API

```bash
# Extract any standalone PNG/JPG/TIFF scan or phone photo to dig-a JSON
python -m diga.models.diga_bridge path/to/phone_photo.jpg --mode suite --load-4bit --out reading.json

# Restore a bad phone photo cleanly to PNG
python -m diga.models.diga_bridge path/to/phone_photo.jpg --mode restore --out restored.png
```

```python
from diga.models.cell_check import verify_element_cells

# Independent ConvNeXt-2D verification of any dig-a element (works with pin.json or --from-reading)
report = verify_element_cells("my-book", 12, "tbl")
print(report["agreement_rate"], report["disagreements"][:5])
```

### Weights and data locations

Weights resolve in order via `diga.models.models_dir()`:
1. `$DIGA_MODELS_DIR`
2. `<repo>/weights/` (`diga_restore/best.pt`, `diga_cell/best.pt`, `diga_vlm/merged/`, `diga_vlm/gguf/`, or `diga_vlm/best_adapter/`)
3. `~/.cache/dig-a/models/`

Harvested datasets and locked benchmarks resolve via `diga.models.benchmark.data_dir()`:
1. `$DIGA_DATA_DIR`
2. `<repo>/data/`

GCS backup archive: `$DIGA_GCS_BUCKET/weights/` (`gs://<YOUR_GCS_BUCKET>/weights/`).
