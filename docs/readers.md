# Ways of reading a page

Cheapest first. `dig-a readers` lists what is set up on this machine.

| reader | gives | cost |
|---|---|---|
| `textlayer` | words and lines | free |
| `ocr` | words with positions (scans) | seconds per page, CPU |
| `diga-suite:4bit` (default), `diga-suite`, `diga-vlm:4bit`, `diga-vlm` | tables or text with cell boxes, from dig-a's own local models ([below](#built-in-local-neural-readers-diga-suite-diga-vlm)) | local GPU (or `llama-server`), one at a time |
| names in `library/readers.toml` | tables, from local document models | about a minute per page, GPU, one at a time |
| `vlm`, `vlm:PROVIDER[:MODEL]` | tables or text from a page or region, with a hint; CSIC gateway, Gemini, or any provider set up ([below](#vision-models-which-one-is-a-choice)) | 20-90 s per call |
| an agent or person at a crop | the truth for that cell | attention |
| `import` | what another pipeline or person produced | — |

Ways of doubting a reading: `dig-a check` (sums, means, line placement), `dig-a identity` (identities the table states), another reading, another source for the same quantity.

- `vlm` calls retry when the shared service answers 429 (busy) or 5xx: after 15, 45 and 90 s, then fail. Parallel reads (`read --times N`, or several `read` in the background) no longer die on a burst of 429.
- A provider's limits, per machine (every dig-a process on it counts): `parallel` (calls at a time) and `per_minute` (requests started in any 60 s, retries included; `DIGA_VLM_PER_MINUTE` overrides) in readers.toml `[vlm.NAME]`. The CSIC gateway's are held by its relay (below).

## The gateway relay

Every call to the CSIC gateway from this machine goes through one local service, `dig-a relay`: dig-a's readings, agents run
on the gateway, any script. It alone has the gateway's key and alone talks to the gateway; it speaks the Anthropic Messages API
(streaming too) on `http://127.0.0.1:18790`.

| | |
|---|---|
| keep it running | `dig-a relay install`: writes `~/.config/systemd/user/dig-a-relay.service` (below), enables and starts it; run again, it changes nothing. After a change to dig-a: `systemctl --user restart dig-a-relay` |
| by hand | `dig-a relay serve` (foreground; a second one refuses) |
| is it up, who used what | `dig-a relay status [--minutes 10 60]`: limits, queue and pause now, then per run: requests, tokens, waits, refusals, the models that answered |
| the key | `dig-a relay key` (from `CSIC_API_KEY` and the other `key_env` names) or `--stdin`: one file, `~/.config/dig-a/keys/csic`, mode 600 |
| log | `~/.cache/dig-a/relay/log-YYYYMMDD.jsonl`: one line a request (time, run, caller, model asked and model that answered, tokens estimated and counted, wait, status, outcome) |

Its limits, in readers.toml `[vlm.csic]` (built-in values in `relay.DEFAULTS`); the gateway's own for the key are 60 requests and
10,000,000 tokens a minute:

| setting | default | what |
|---|---|---|
| `per_minute` | 50 | requests sent in any `relay_window_s` (the library sets 50) |
| `parallel` | 12 | requests in flight (the library sets 12) |
| `tokens_per_minute` | 6,000,000 | tokens in any 60 s: estimated from the request before it is sent (text bytes / 3, an image by its pixels / 784, plus up to 2,000 out), then counted from the answer's usage |
| `relay_deadline_s` | 300 | longest wait in the queue; then a 429 that says why and what the queue holds |
| `relay_window_s` | 62 | the window the limits hold over: the gateway's 60 s plus 2 s for the way there |
| `relay_pause_s` | 60 | pause after a 429 or an overload when the gateway gives no `retry-after`; doubles while they repeat |
| `relay_port` | 18790 | where it listens (this computer only) |

- What the limits promise, in requests the gateway receives: a request counts from the moment it is granted, in every window,
  until its bytes have left the relay, and from then on at that moment. So in any 62 s at most 50 requests (and 6M tokens; a run
  at most its cap) leave the relay, and the gateway receives at most 50 in any 60 s while a request takes under 2 s to get there.
  The machine's shared minute (`lib.per_minute`, which another relay or an older dig-a process also takes) is taken right after
  the grant, without waiting: when it is full the grant is given back and the request waits in the gate again, holding nothing.
  So its stamps mark sends too. Between grant and send there is then only the connection and the write; a connection that
  hangs holds its in-flight slot for at most the socket timeout, 900 s, so at worst all `parallel` slots (12) for 900 s.
- Waiting callers are served by run (`x-diga-run`, a run's `DIGA_RUN`): the run that started fewest requests in the last minute
  first, a run's own in the order they came; nothing is dropped. A run may carry its own cap (`x-diga-cap`).
- The gateway's remaining counts (`x-ratelimit-api_key-remaining-*`, on answers that are not streamed) are obeyed when lower
  than the relay's own: another user of the same key (whep-extract) counts too.
- A 429 or an overload: no request goes on until the pause ends; then one at a time until one is answered. The request that met
  it is asked again once after the pause; the caller waits meanwhile. A client's own retries queue at the relay like any request.
- A caller that hangs up while it waits is never sent on.
- What pauses everyone: 429 or 529; a 503, a 5xx with an empty body, or an error whose body says overloaded, rate limit, too many
  requests, throttled, over capacity, try again later, bad gateway, gateway timeout, service unavailable, no server is available,
  temporarily unavailable, no healthy upstream or upstream connect error. Not when the body says a feature is missing (disabled,
  not supported, unsupported, not implemented: the 503 "Token counting is disabled"), and not any other error (a plain 500): those
  go back to their caller at once, are not asked again, and nobody waits. A 502 or 504 pauses but is not asked again.
- Only `POST /v1/messages` is sent on to the gateway (an allowlist, `relay.FORWARDED`), exactly so: the request-target as the
  client wrote it must be `/v1/messages` with nothing but a query (no trailing slash, `;params`, `#fragment`, `%`-encoding, absolute
  form or leading `//`), and what goes on is `/v1/messages` with the query rebuilt from its parsed fields. The relay answers itself
  `POST /v1/messages/count_tokens` (its estimate of the input plus 15%; Claude Code asks it right after a compaction, for the files
  it brings back into the context) and `GET /v1/models[/ID]` (the provider's model, plus `relay_models`). Any other path or method
  gets a 404 (or 501) from the relay and is never sent on; `Upgrade`, `Connection` and the client's own keys are dropped.
- The estimate, against the gateway's count on 380 requests of 2026-11-28 over 5,000 tokens: median 1.02 of the true input, 1st
  percentile 0.88 (contexts holding many images), 95th 1.30 (text only: about 3.1 to 3.6 bytes a token, counted as 3).
- `harness run` and `stream` refuse to start while the relay is down (with the command that starts it), rather than let each unit
  fail; a single reading fails at once with the same words.

The unit `dig-a relay install` writes (paths of this checkout):

```ini
[Unit]
Description=dig-a relay: the one way to the CSIC gateway (docs/readers.md)

[Service]
ExecStart=/path/to/dig-a/.venv/bin/dig-a relay serve
WorkingDirectory=/path/to/dig-a
Environment=DIGA_HOME=/path/to/dig-a/library
UnsetEnvironment=ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN CSIC_API_KEY CSIC_LLM_API_KEY DIGA_VLM_KEY DIGA_VLM_KEY
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
```
- Runs are started without the key (`runner.child_env` drops every `key_env` name of a relayed provider); a provider whose url is
  the gateway's host goes through the relay whatever its settings say; `DIGA_RELAY_URL` may name only a loopback address.
- What an agent running as the same user can still do: read the key file, or the key where the desktop session still holds it
  (`systemctl --user show-environment`, `~/.config/whep/csic.env`), and call the gateway itself. Closing that takes a system user
  of its own for the relay, owning the key file, with agents unable to read it.

## Vision models: which one is a choice

`--reader vlm` uses the default provider; `--reader vlm:NAME` picks one, `vlm:NAME:MODEL` also its model (e.g. `vlm:gemini:gemini-3.1-flash-lite`). Not everyone has every key: `dig-a readers` marks each provider `available` or `no key`, and a provider without a key is simply not used.

| provider | API | model (override) | key, first found |
|---|---|---|---|
| `csic` (default) | Anthropic messages, through the gateway relay (above) | `DIGA_VLM_MODEL` | the relay's key file (`dig-a relay key`) |
| `gemini` | Gemini `generateContent` (thinking low, JSON answers) | `gemini-3.8-flash` (`DIGA_GEMINI_MODEL`) | `DIGA_GEMINI_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, file `~/.config/dig-a/keys/gemini` |

- `DIGA_VLM_PROVIDER=gemini` makes Gemini your default.
- A library adds a provider, or changes one's fields, in `library/readers.toml`; `api` is `anthropic`, `openai` (any `/chat/completions` server: vLLM, Ollama, OpenAI) or `gemini`. Never a key there: name where each person keeps it.

```toml
[vlm.local]
api = "openai"
url = "http://127.0.0.1:8000/v1/chat/completions"
model = "Qwen2.5-VL-7B"
key_env = "LOCAL_VLM_KEY"          # or key_file = "~/.config/dig-a/keys/local"
family = "qwen"                    # else guessed from the model name
```

- A reading through the relay records the model that answered (`answered_by`, the gateway's `x-litellm-model-name`, e.g.
  `hosted_vllm/Qwen/Qwen3.8-Flash-Next-FP8`, where `default/llm` was asked); `dig-a cost`, `show` and votes name it. A gateway
  reading made before has none: it shows as "model not recorded".
- Every reading records `provider`, `api`, `model`, `family` and `usage` (input/output tokens; Gemini's thinking tokens count as output) in its method, so `dig-a cost` counts it and a vote knows which readings are independent (two Qwen readings are one family, Qwen and Gemini two).
- `read … --blocks` (R56) asks any provider for the page's blocks and figures with boxes as `box_2d` [ymin, xmin, ymax, xmax] in thousandths of the image (Gemini's own convention; dig-a turns them into x0 y0 x1 y1 permille of the page, the region taken into account). Measured on Crockett pdf 69 with `vlm:gemini` (gemini-3.8-flash, 21 s): 25 blocks, both figures and all 18 labels with boxes; checked on the scan, every block box and label box was on its print, figure boxes within ~7 permille of the layout's picture regions; OCR words then placed 24 of 25 blocks more tightly (the 25th, a bold display the OCR reads as '00 uIs 00', keeps the model's box, which is right).
- To compare: `dig-a reread REF --reader vlm:gemini` keeps a second reading beside the first and says where they differ.

## Built-in local neural readers (`diga-suite`, `diga-vlm`)

dig-a ships four built-in local readers trained on its own verified historical scans (`src/diga/models/`; full architecture and unseen-book benchmarks in [custom-models.md](custom-models.md)):

| reader | family | runs |
|---|---|---|
| `diga-suite:4bit` (default) | `diga-multi-family` | adaptive `DigaRestoreNet` + 4-bit `DigaVLM` (or live `llama-server`) + `DigaCellNet` check and zoom arbitration |
| `diga-suite` | `diga-multi-family` | the same closed loop with BF16 `DigaVLM` |
| `diga-vlm:4bit` | `diga-vlm` | grounded 4-bit `DigaVLM` (or live `llama-server`) alone |
| `diga-vlm` | `diga-vlm` | grounded BF16 `DigaVLM` alone |

- **Default reader and cloud `vlm` fallback.** `dig-a read`, `dig-a reread`, and `dig-a stream` choose `diga-suite:4bit` automatically (`readers.default_reader`) whenever an ML runtime and local VLM weights (or a live `llama-server` at `DIGA_VLM_SERVER`, default `http://127.0.0.1:18795`) are present. On a CPU-only machine without local models, dig-a falls back to `vlm`. Override globally with `DIGA_DEFAULT_READER` (for example `DIGA_DEFAULT_READER=vlm`) or per call with `--reader`. Set `DIGA_VLM_BACKEND=pytorch` to force local PyTorch weights instead of `llama-server`. Because `diga-multi-family` and `diga-vlm` are separate families from cloud providers (`qwen`, `gemini`), pairing a local reading with `dig-a reread REF --reader vlm` gives two independent families.
- **Grounded cell boxes (`dig-a pin --from-reading`).** Every table reading embeds per-row `cell_boxes` and curved `cell_polys` in page permille `[0..1000]` (and per-line `box` coordinates for text; stacked band strips under `reread --bands` omit strip-local boxes). Running `dig-a pin REF --from-reading` records those boxes directly without post-hoc OCR matching. They count as boxed by the reading, not traced; `dig-a pin REF` shows them.
- **ML worker daemon and GPU turns.** The lean `.venv` needs no `torch`. When `torch` is absent, `diga_bridge` locates the ML interpreter in order (`DIGA_MODELS_PYTHON`, `<repo>/.venv-ml/bin/python`, `~/.cache/dig-a/ml-venv/bin/python`) and spawns a background Unix-socket worker so loaded weights stay warm across calls (exits after `DIGA_ML_IDLE_TIMEOUT`, default `600` s; set `DIGA_ML_DAEMON=0` for a one-shot subprocess per call). The caller holds the shared R134 GPU lock (`DIGA_GPU_LOCK`, default `~/.whep-extract/locks/slot-gpu-gateway.lock`) for each reading or cell check.
- **Weights path.** Resolved in order by `models_dir()`: `$DIGA_MODELS_DIR`, `<repo>/weights/`, `~/.cache/dig-a/models/`.
- **Managing and checking models (`dig-a models`).**
  - `dig-a models status [--json]`: shows the active default reader, resolved weights directory, ML runtime, `llama-server` status, installed checkpoints, and library book count.
  - `dig-a models check REF [--dpi 300] [--min-conf 0.78] [--json]`: runs `DigaCellNet` independently over every pinned cell of `REF`, printing agreement rate and disagreements at or above `--min-conf`. Read-only evidence; it changes no cell.
  - `dig-a models harvest [--only all|restoration|benchmark|cells|vlm] [--out DIR] [--workers 8]`: exports verified ground-truth datasets from settled books while `src/diga/models/splits.toml` keeps validation and test books locked against leakage by slug, edition group, and PDF `sha256`.

## Local models as a second reading (measured 2026-11-11)

12 settled pages (IIA 302-305, 328-329, 372-373; FAO 21, 24, 26, 27), each local model on the whole page at 200 dpi, figures compared in order with the settled content. Qwen (the vlm) had 94.4% right.

| model | right | s/page | agrees with Qwen on | wrong where both agree | Qwen errors it disagrees on |
|---|---|---|---|---|---|
| paddle-vl | 84.0% | 49 | 79.7% of cells | 13 | 259 of 275 (94%) |
| oxr | 80.2% | 138 | 77.5% | 33 | 214 of 275 |
| teleocr | 66.2% | 70 | 63.3% | 38 | 231 of 275 |
| hunyuan | 56.5% | 77 | 53.3% | 5 | 232 of 275 |

- None is a better first reader than Qwen.
- paddle-vl is the useful second reading: looking only where it and Qwen disagree (~20% of cells) would find 94% of Qwen's errors, at ~1 min of GPU per page. Agreement is not proof (13 cells wrong in both). Not yet tried as a gate in a unit.
- Held-out check on 26 more pages (FAO 53-71, IIA 384-395), paddle-vl only: it agrees with Qwen on 70% of cells, 10 of those wrong (~0.2%); where it disagrees it finds 310 of Qwen's 388 errors (80%; FAO 92%, IIA 74%). So disagreement misses a fifth of the errors: it cannot replace comparing with crops. Agreement is a strong sign of right (10 wrong in ~5 600 agreeing cells): a book where an agent's look is too costly could look only at the 30% that disagree, accepting ~0.2% wrong. Not used so far: every unit still compares all cells.
- Raw answers: scratchpad of session e1e2c2b8 (`local/`), not kept.

## The one GPU: every local model in its run's turn (R134)

One model on the GPU at a time (12 GB; two at once crashed a Paddle run). Everything that uses it goes through one queue,
`lib.device` on the GPU's lock file (`words.gpu_lock`, `words.Worker`, `readers.device_of`):

| user | command | a turn |
|---|---|---|
| page OCR (PaddleOCR words), layout | `ocr`, `layout`, `repin` | a page; the GPU is given up between two pages when another run is owed it |
| close-ups (PP-OCRv5 on crops) | `pin`, `crossread`, `repin` | a request (the crops of one call) |
| character confidence (PaddleOCR-VL on cells) | `unsure` | 24 cells |
| local readers (`lock` in readers.toml) | `read --reader paddle-vl`, `hunyuan`, `oxr`, `teleocr` | one reading; an outside program cannot give the GPU up half way |
| built-in local neural readers and cell check | `read --reader diga-suite:4bit`, `diga-vlm`, `models check` | one reading or cell check; caller holds the lock while the `.venv-ml` worker stays warm |

- **Who is served.** By run (`DIGA_RUN`; without one, the command's process group): when the GPU is free it goes to the waiting run
  that had it least in the last 120 s (equal: the one that waits longest), and within a run to the request that came first. A run
  that does not wait is owed nothing; the GPU is never left free while a dig-a request waits.
- **Giving it up.** A holder with more to do asks at each boundary (a page, a request) whether another run is owed the GPU (one
  that waits and did not have it at all in those 120 s, or had it at least 10 s less); then its model leaves the GPU and it takes
  its turn again. So a run that comes is served at the holder's next boundary, and two runs that both want the GPU all the time
  change places every 20 s of work, not at every page. A holder that sits idle (a `pin` busy on the CPU between two requests) gives it up as soon as
  anyone waits, and after 60 s in any case.
- **The lock file** (`~/.cache/dig-a/locks/gpu.lock`, override with `DIGA_GPU_LOCK` or `DIGA_GPU_LOCK`) is held by whoever
  has a model on the GPU, as before. Beside it: `.queue/` (who waits: run, process, since when), `.use` (who had it in the last
  120 s), `.holder` (who has it: pid, name, since when, run, what for). A program that is not dig-a takes the file as before and is
  not seen in the queue.
- **The wait is said** after 2 s and every minute: who holds the GPU and for what, the runs that wait in the order they will be
  served, and how many earlier requests of the same run come first.
- **No priority** of one kind of run over another: a run that reads a whole book and a unit that cleans a page each get their turn.

Measured 2026-11-26 on this machine (RTX, 12 GB, 2 GB of it the desktop's):

| | seconds | GPU memory |
|---|---|---|
| a page of words (PP-OCRv5 server, tiled) | 2.2 to 4.9 | 3.8 GB |
| a request of 20 close-ups | 0.5 to 1.0 | 0.45 GB |
| a page of layout | 0.14 (the first 1.0) | 0.7 GB |
| a reading by PaddleOCR-VL (`paddle-vl`), 40 seen | 15 to 150, half of them 26 to 49 | 8.1 GB (once 9.2) |
| a PaddleOCR worker's start, as the code stood (all of it holding the lock) | 4.6 to 5.6 | |
| the same now: its imports, off the GPU while the run waits / the model, on it | 1.9 / 1.8 to 2.0 | |
| the first request after a start, more than the next ones | 0.4 (close-ups) to 1.3 (a page of words) | |
| a worker's stop | 0.2 (0.9 as the code stood) | |

- So no two of them stay loaded together (words and a local reader are 11.9 GB of the 10.3 free), and giving the GPU up means a
  model start when the turn comes back: 2.2 to 3.5 s now (stop, model, a slower first request; the imports are done off the GPU
  while the run waits, and the process leaves without taking its models apart), 6.5 to 7.8 s as the code stood.
- A 20-page `ocr` in one run, and one `crossread ROW --no-vlm` every 12 s from another (7 requests, 6.3 to 6.9 s each alone):

| | the batch | a request waited for the GPU | served |
|---|---|---|---|
| before | 53 s (gave nothing up) | 0, 8, 18, 21, 25, 38, 67 s | third, second, fifth, fourth, first, seventh, sixth asked |
| now, the GPU otherwise free (measured before the 10 s rule) | 93 s: its 49 s alone, 26 s of the requests' turns, 18 s of 7 model starts | under 2 s each (2 s twice) | in the order asked |
| now, with the 10 s rule, a live run's reader (not yet in the queue) taking the GPU for 12 s at the start and 10 s in the middle | 108 s, given up 5 times | 9, under 1, 15, 7, 5, under 1, under 1 s | in the order asked |

  All of it was done after 93 s in the first two rows: what the batch loses the requests gain. Alone the batch takes 49 s
  (53 s before: the next page is rendered and the last one kept while the worker reads). In the third row the first request's
  9 s were the reader's and one page of the batch; of the 15 s, 5 were the batch going on until it was 10 s ahead and 10 the
  reader's. The third row has not been measured on a free GPU.
- A `pin` of a heavy page (Indisch pdf 360: 502 figures, 56 s, most of it RapidOCR on the CPU) keeps the GPU for 54 s when
  nobody else waits, from its first close-up to its end (as the code stood it kept it so whoever waited). With another run asking
  meanwhile it had it for 9 s and for 15 s, and six requests of the other run were served in between, in the order asked (one
  sample, with a local reader of a live run on the GPU at its start).
- A long-lived worker that serves every request would save the model starts (2.2 to 3.5 s a handover, and the start each `pin` or
  `crossread` pays anyway: about 2.5 of a 6.3 s request). Not built: it could not stay loaded beside a local reader, and whep-extract
  must be able to take the lock file.

## Asking the readers about cells (R108)

The order of evidence for a figure: (1) a reader on the whole table (`dig-a read`); (2) the readers again on a crop of each place
in question, `dig-a crossread CELL [rNNN/COL …] | REF/ROW | REF --open | SLUG/pN --box …` (src/diga/crossread.py); (3) the agent's
own eyes only where they still disagree, or for what no reader can say. It writes nothing; what it says is never a check against the
print (`--seen` is what the agent saw).

| part | what it does | cost a place |
|---|---|---|
| description | the default vision model on a crop of the cell with its neighbours, the cell framed in red, ≥ 72 px high; told nothing of the stored value; answers `crossread.DESCRIBE` as JSON | 1 gateway call: median 2.8 s, ~715 tokens |
| local OCR | PP-OCRv5 (GPU lock) and RapidOCR (CPU) on a tight crop of the cell, the words whose middle lies in it | one batch a page: ~2-5 s a page, then a fraction of a second a cell |
| free | the page OCR's word the pin found, the element's other kept readings | — |
| arithmetic | the table's sums, printed percentages and rates (as `check`) with each value read, and with the cell held | up to a second |

The description (`DESCRIBE`): `text` (the characters as printed: digits with points, commas and spaces, sign, brackets, dash or
leaders, repeat marks; `?` for one not made out), `marks` (keys, asterisks, daggers, letters beside the figure, each with its side
and whether raised), `unclear` (each doubtful character: position, what it could be, why: faint, smudge, broken type, cut by the
edge or a rule, show-through), `kind` (print, handwriting, pencil, stamp, corrected on the page), `left right above below` (what is
printed beside the frame), `on_line`, `rule` (a rule crosses the figure), `sure` (0-1). The reading compared is `marks` left +
`text` + `marks` right, in dig-a's notation ('2) 8.1').

**Verdict.** `AGREE` only when all of these hold: the description and an OCR engine read the stored figure (`crossread.agrees`:
digits, points and commas in their places, sign, an opening parenthesis, a star before it; a bracketed count dig-a holds apart as
`8[(1)]` is read as printed beside it); no reader reads it otherwise; every mark beside the figure is in the stored value (or held
apart by the reading), and no key the stored value holds is missing; nothing unclear; print; on its line; no rule across; `sure` ≥
0.8; no value read closes more of the arithmetic and no sum through the cell fails as stored; the cell has its own word (not only
its grid slot); and its figure holds no digit the book's own corrections often found misread (`crossread.lookalikes`: replaced in ≥
20 one-digit corrections and ≥ 20% of them; today Mappas `0`, Censo ejidal `8 3 0`, the French `1`). Else `LOOK`, with every reason.
A cell of words with a figure ('Cameroun français 1)') is compared letter by letter too (accents and case kept, punctuation and
spaces not); a fraction or a raised or lowered digit is a character of the figure ('2½' is not '2¼', '0,05¹/₈' not '0,05¹/₄', '16½'
is '16 1/2'), as the second judge (20261120T152959-judge-1f69) asked: with perfect readers over the library's 3,788 corrections,
false AGREEs fell from 920 to 740, none of them letters or fractions (the rest is notation: keys written as `k)` or held in `[ ]`,
thousands spaces, dashes and apostrophes in prose). A book's mark inside its figures (Mappas' cifrão, numfmt `parts`) read as any
one character is the same figure, but the mark is then not confirmed, and the verdict says so: "AGREE … digits agree; the reader
gave 'D' where the book prints its mark (not confirmed)".

**Measured 2026-11-20** (scratchpad of the R108 session, `r108/`; nothing written to the books; csic `Qwen/Qwen3.8-27B`, PP-OCRv5,
RapidOCR). Corrections agents made by eye (`correct` with `--seen`, the cell's box pinned, its value still the corrected one), each
judged on the value it replaced and the table as it stood before: 350 sampled across the six accepted books, all 83 of the
separator and sign kind (the judge's 68 plus Anuario 1943), 60 raised keys run into a figure (FAO 1949) and 60 bracketed counts left
out (Indisch 1940). Also 219 cells agents checked and left, 180 ordinary figure cells (no correction, check or doubt), 30 a book.

| book | digits | held | marks (point, comma, sign, key notation) | blank/dash | raised key run in | bracketed count left out | checked: no look | ordinary: no look |
|---|---|---|---|---|---|---|---|---|
| Censo ejidal 1935 | 35 / 0 | 13 / 0 | 1 / 0 | 1 / 0 | | | 1 of 30 | 6 of 30 |
| Mappas Brasil 1841-42 | 57 / 2 | 58 / 0 | 1 / 1 | 2 / 0 | | | 1 of 60 | 2 of 30 |
| French 1928 p1 | 31 / 0 | 17 / 1 | 3 / 0 | | | | 3 of 40 | 6 of 30 |
| IIA 1938-39 | 20 / 0 | 2 / 0 | 18 / 0 | 23 / 0 | | | 6 of 40 | 6 of 30 |
| FAO 1949 | 10 / 11 (keys) | | 20 / 11 | 11 / 0 | 27 / 33 | | 1 of 19 | 10 of 30 |
| FAO 1952 | 7 / 0 | | 31 / 8 | 1 / 0 | | | 4 of 30 | 14 of 30 |
| Indisch 1940 | | | 7 / 0 | | | 60 / 0 | | |
| Mulhall 1899 | | | 9 / 0 | | | | | |
| Anuario 1943 | | | 18 / 3 | | | | | |
| all | 160 / 13 | 90 / 1 | 108 / 23 | 38 / 0 | 27 / 33 | 60 / 0 | 16 of 219 | 44 of 180 |

(caught by a LOOK / missed by an AGREE)

- What slips through: raised footnote keys printed in front of a figure (FAO 1949: 44 of 81 such corrections, counting the 11 the
  table files under digits; the model reads '²⁾8.1' as '28.1' even when asked about raised marks, and asking for each character's
  height did not help on 8 tried); how dig-a writes a key or a star (a star the reading held apart, 'Inde 14' → 'Inde 14)': notation,
  not print, 13); separators the readers read alike and wrongly (Anuario '28 00' printed 28,00, 3); one 8 read for 3 by every reader
  (Mappas p208 '4.811'); one fraction written ½ for 1/2; one digit an agent held.
- So: a figure in a book that prints raised keys in front of its figures is not settled by AGREE (FAO 1949, FAO 1952): the agent
  looks at those figures. That is book matter, said in the book's brief.
- Of the 83 separator and sign corrections, 70 are LOOK with the real readers (13 AGREE: 9 stars and spaces of notation, the 3
  Anuario separators, 1 more); had both families read the print, 81 of 89 in the library would be LOOK (the 8 others differ by a space).
- What the description adds over its text alone, on the same 952 cells: misses 95 → 70, ordinary cells saved 60 → 44. `on_line` is
  the field that earns most (17 misses, mostly raised keys, at 14 ordinary cells); `marks` and `unclear` a few; `kind`, `rule` and
  `sure` changed nothing here.
- Looks saved: 24% of ordinary figure cells (FAO 1952 14 of 30, Mappas 2 of 30), 7% of the hard cells agents checked. Without the
  book's look-alike digits it would be more, at the cost of 9 digit misreads (Mappas 8 of 59, the French 1 of 31, measured with
  the first prompt).
- Both families agreeing on one other value was the print in only 64 of 126 cells (first prompt): the readers say where to look,
  never what to write.
- The gateway answered 429 at 12 calls at a time (retried; 1 call lost of 952); the 90th percentile of a call was 62 s with retries.

## What a reading is told: cells and running text (R81)

| rule | where it holds |
|---|---|
| write what is printed; a picture is ▣, never a look-alike (`readers.BASE`) | everywhere |
| thousands without the gap (2 496 → 2496); an empty cell ""; a dash or dots standing for a value "-"; a footnote key in its figure's cell (`readers.CELL_RULES`) | a table's cells only: `TABLE`, and the cells of a table a blocks reading gives whole |
| dashes as printed (— – -), leader dots kept, figures spaced as printed, quotation marks and apostrophes as printed, æ œ as printed, a type ligature (ﬁ) as its letters; footnote keys where they stand (`readers.PRINTED_RULES`) | running text: `TEXT` (line by line), the blocks of `read --blocks` (headings, paragraphs, notes, captions, labels) |
| a word broken at a line's end keeps its hyphen | `TEXT` (one string per printed line) |
| a word broken at a line's end is joined (the break's hyphen dropped, a word's own hyphen kept) | a block of `read --blocks`: a paragraph is derived text ([blocks](blocks.md)) |

- `contents` (index, contents) has its own fields: `leaders` true/false, no dots written; `see` asks a free question; neither carries the rules.
- Nothing after the model changes these characters in what is stored. Folded for comparison only: `coverage.fold`, `pin.shape`,
  `element._norm` (a label, to pair lines), `structure._fold`, `lines` (letters and digits), `numfmt.value` (– and − read as minus,
  for the number only), `markup.agrees` (spaces in figures); a cell against another reading of it: `printed.read` ([printed.md](printed.md)). Changed when stored: a footnote key moved out of a table cell (`readers.unmark`, kept apart), a raised key written `^2^` kept with its carets in the plain text (`readers.raised_keys`) and set apart from the figure,
  '&' taken out of a display's LaTeX lines (`blocks._split_display`: alignment, not print).
- Readings record `prompt_version`; `2026-11-17a` is the first with the split. The refresh item `build` lists running text read
  before it (a blocks reading's blocks of their own, a text read line by line by the vision model) that holds a lone hyphen where a
  dash would stand (`refresh.hyphens_for_dashes`, answerable): Mulhall 1899 4 texts (pdf 27, 647, 648), 10 places; IIA 1938-39 pdf 8,
  1051, 3 places; none elsewhere.
- The table prompt (with its markup rules) is the same text as before, word for word.
- Measured 2026-11-17, one blocks reading a page with the old and the new prompt (csic, default model; nothing stored), against the
  line-by-line parts (Mulhall cL/cR) or the scan:

| page | printed dashes in running text | before | after | other |
|---|---|---|---|---|
| Mulhall 1899 pdf 744 | 12 (':—' ×11 and one more, cL/cR) | 0 (12 ':-') | 12 | leaders kept both times, 4 → 6 dots a run (about 14 printed) |
| Mulhall 1899 pdf 665 | 10 (cL/cR) | 0 (10 ':-') | 10 | |
| Mulhall 1899 pdf 762 | 11, all in blocks that are parts | – | – | no running text of the reading's own |
| Crockett pdf 51 | 2 ('NOTE. — These', 'Others. — Suppose') | 0 | 1 | 'NOTE. - These' both times |
| Crockett pdf 69 | 'NOTE.—At', 'Angles.—Let', signature '— 5' (from the readings; not counted on the scan) | 2 | 3 | 'Angles.—Let' dropped before |
| Crockett pdf 188 | 2 | 2 | 2 | |
| Hertslet v1 pdf 169, 263 | 5, 4 | 5, 4 | 5, 4 | p263 'lxxviii' read 'Lxxviii' after (a letter, not a rule) |
| Indisch pdf 2, 14, 346 | 1 (head) | 1 | 1 | p2 'n.l.' read 'n.1.' after; p346 the raised ^(1)^ written plain after (noise of one ask) |
| Hertslet v1 pdf 249 (a list read as a table block) | — in cells 10 | 10 | 10 | cells: “ ” and „ as printed after (straight quotes before) |

  No figure in a sentence or a cell came back spaced; no table block lost a "-". The old rules hurt the colon dash above all (a
  ':—' before a table reads as "a dash standing for a value").

## Footnote keys as printed (R151)

- Stored: a raised key a reader writes in carets (`^2^750`, `Kenya ^14^`, `^2,4^ 866`, `^*^1 050`, `750^3^`) keeps its carets in
  the plain text and is set apart from the figure (`readers.raised_keys`, `readers.unmark`): figure 750, key `^2^`, never 2750.
  Before, `demark` turned `^2^ 750` into `2 750`: of fao-crops-1953's markup readings, 1,278 figure cells had a raised key in carets
  and 1,205 of them ran it into the figure (the reason the FAO hints ask for `N)`); 1,270 are set apart now. A reader's superscript
  characters (`²750`) read as the same raised key.
- The base prompt is unchanged (`2026-11-24a`): a book that prints its keys raised reaches the reader through its own fact
  (`dig-a fact SLUG keys "raised bare"`, `readers.key_line`) and its own hints. A rule for every reading waits on a trial with an
  A/A arm, three runs an arm, the books' own hints and two books that print keys on the line: the first trial (5 pages of
  fao-crops-1953, iia-1938-39 and indisch-verslag-1940, two runs, no hints) kept far more FAO keys (27 → 152 of 327) but called
  on-the-line keys raised on iia-1938-39 (88 → 54, 132 → 93 right) (judge 20261127T230615-judge-d65b).

Prompt versions (`readers.PROMPT_VERSION`):

| version | what changed |
|---|---|
| 2026-11-24a | a brace grouping lines gives each line the label beside it; never a character of a cell (R127) |
| 2026-11-17a | cell rules only in cells; running text keeps the print's own characters: dashes, leaders, spacing (R81) |
| 2026-11-14a | pictures printed among the text (drawn character forms, seals, symbols) are ▣, never a look-alike |

## Slipped lines (R115)

A reading slips when it puts a run of figures a line (or more) off their labels: Tabgencom pdf 66, the vision model gave 'Fils de
coton' the figures of 'Fils de laine' and so on down five lines; the agent wrote "slid labels" and retyped the table, and nothing
recorded why. `dig-a slips REF` (read-only) and `check:slip` (raised by `dig-a check`, one doubt per run) find it on the page
(src/diga/slips.py):

| step | how |
|---|---|
| each row's line | its label found in the rough layer (OCR words or text layer), rows matched to the hits in order down the page; lines that share their first words under a brace by their own words; a label found inside another ('NORTH. HEMIS. — Totals') does not count; labels printed on both sides of a page: the side most were found on. A row with no label found: placed by its own figures when most sit on one line |
| each figure's place | its digits in the rough layer, in its column's band; the figures' height against their labels' fitted over the table (tilt, curve, a column set half a line low) from rows whose label is one line |
| a figure off | on another row's line itself (not between lines), that row holding figures (not a heading) |
| a run | two rows or more in a column off the same way (one more or less where the reading skipped a line), joined across columns; 3 figures at least, at most 3 lines off |
| raised when | on 30% of its lines the page prints the figure the table holds that many lines off ("the figures one line away"), and 80% of the page's other figures sit on their own rows |

The doubt's fields: the lines, the columns, the shift, per figure the line it is printed on, per line what the page prints there
and which line of the table holds it, the kept readings that have the run where the page has it, the table's failing sums that
close once it is moved. The doubt asks to check the print first. `dig-a slips REF --move iNNN --crop "DPI: rNNN/col=FIG"` moves the reader's figures back where the page confirms them, once a crop names a figure on a line of the run as the move puts it (or a sum closes only moved; a crop that shows another figure refuses it: Anuario 1923 pdf 22) (nothing typed;
the run's first or last line, whose figure the reading lost, is named and left).

**A diagnosis is a record** ("we still dont know why agents decide the extraction seems slipped"): an agent that judges a reading
wrong says so as fields before acting, `dig-a diagnose REF --kind KIND --rows … --cols …` (also `dig-a slips REF --diagnose`), with
what showed it; dig-a checks every piece for every kind and refuses what contradicts it.

| kind | says |
|---|---|
| `shift` (`--shift K`) | the figures of these lines are printed K lines on |
| `merged`, `split-line` | printed lines made one, or one line made two |
| `lost` | figures printed on these lines the reader left out |
| `missing-rows`, `extra-rows`, `cut` | printed lines not read; lines the print does not have; a region cut off or a clipped edge |
| `lost-column`, `extra-column`, `split-column`, `misplaced-column` | a column lost, made up, split or joined; figures in another column |
| `header-as-data`, `labels`, `marks`, `misread` | heads read as data; labels or roles; keys, dots, dashes, separators; figures or words read otherwise |

| evidence | checked |
|---|---|
| `--crop "300: r020/c03=77 …"` | shift: each named figure is the reader's figure the shift puts there. Any other kind: one named cell at least differs from the table (else the crop shows the table right); lost: the figure is nowhere on its line; misplaced-column: it is on its line in another column |
| `--sum "RELATION"` | closes with the figures moved or seen and not as the table stands; with none, fails as the table stands |
| `--from-reading RID` | a shift's figures where the shift puts them (60%); more or fewer lines (missing, cut, merged; extra, split); more or fewer columns (lost, extra, split column); else other values in these cells |
| `--from-issue iNNN` | a doubt with fields on these lines or columns (a check's, a disagreement, one recorded with --relation/--crop/--same/--read) |

Tabgencom pdf 66 as fields: shift +1 on r017–r023 (crop names 77, 798, 753, 151 on r020–r023), merged r017 ('Pierres gemmes' and
'Fers et aciers' one line: the crop shows dots and 322 where the reading has 9.591), lost r017/c03 (636) (tests/test_slips.py).

Replacing a table's reading (`adopt`, `import --adopt`, `reread --adopt`, `--bands --adopt`) when it changes cells, and `amend` of 3
cells or more, name what they answer (`--answers iNNN`: a diagnosis or any doubt with fields) or are refused (the maintainer is
exempt); an adoption that changes no cell (heads, roles, notes) is not asked. The adoption records what it answers, closes it, and
closes as 'adopted' only the doubts of changed cells it covers: the others stay open (8,167 were closed in bulk before). What
a diagnosis covers is what its evidence shows (judge c355): a shift its lines and the cells its figures move to; any other kind
the crop's named cells that differ and the cells where another reading differs (`shows` in its fields), never its whole
`--rows`; a doubt its own cell. A diagnosis whose evidence is the reading being adopted answers nothing (circular). The
one-step paths (`import --adopt`, `reread --adopt`, `--bands --adopt`) doubt the differing cells first, as `import` then
`adopt` does, so the uncovered ones stay open on every path (tests/test_slips_probe.py: the judge's probe).
Measured on the library (scratchpad `r115/kinds.py`, `kinds.out`): of the 1,654 adoptions that replaced a table's base, the reason's
own words name a kind for 1,610; of the 44 left, the 25 read by hand are a box widened (cut), columns named (header-as-data), a vote
of readings (batch, not gated), a structure backfill that changes no cell (not asked), or no reason at all ('x'). Of the 269 passes
of 3+ cells, 254 name a kind; the 15 left are footnote numbering (labels), a sum restored (misread with --sum), votes (not gated).

**Measured 2026-11-20** (session scratchpad `r115/`: ev2.py, rep2.py, rep2.md per case; nothing written to the books). Each
machine reading of the survey as it was before any fix, laid out as the table, against its page's rough layer (the OCR cached for
the page; no other readings used): the 53 that slipped (survey truth: 1,271 figures), and the 2,456 the survey found clean (87,589
lines) for false alarms. Thresholds chosen on one part and reported on the other:

| set | slipped readings found | slipped figures in found runs | raised runs on a real slip | false alarms in clean readings | per 1,000 lines |
|---|---|---|---|---|---|
| chosen on IIA (0.2, 0.6), reported on the other books | 7/23 | 181/489 | 10/17 | 28 runs in 24 of 2,221 | 0.35 |
| chosen on the other books (0.3, 0.9), reported on IIA | 15/30 | 234/782 | 17/20 | 6 runs in 5 of 235 | 0.80 |
| dig-a's (0.3, 0.8), all | 24/53 | 458/1,271 | 29/42 | 27 runs in 24 of 2,456 | 0.31 |

| book (dig-a's thresholds) | slipped found | false alarms / 1,000 lines |
|---|---|---|
| IIA 1938-39 | 17/30 | 0.94 |
| Tabgencom 1928 | 5/9 | 0.36 |
| FAO 1952 | 1/1 | 0.27 |
| Indisch 1940 | 1/4 | 0.23 |
| FAO 1949, Mappas, Mulhall, Anuario 1943 | 0/2, 0/3, 0/3, 0/1 | 0.32, 0.21, 1.11, 0.06 |
| Anuario 1923, 1932 | — | 1.27, 0.09 |

- Patterns that look like a slip, in clean readings: the same figure on consecutive lines 0.40 / 1,000 lines, repeat marks
  (», Idem) 0.85, sparse columns 0.28, a total equal to one of its lines 0.39.
- Since the judge (59b1): the tilt of a text layer is read from the table's own lines and a row's figures are traced along
  their printed line; false alarms 0.45 → 0.31 per 1,000 lines (Anuario 1923 6.37 → 1.27), found 24/53 as before.
- On the tables as they stand (4,393), before the judge's changes: 27 runs in 21 tables; `check:place` on the same tables: 2,782 doubts in 683 tables.
  Indisch 1940 (placement turned off as noise): 11 runs in 7 of 566 tables against 1,088 doubts in 80.
- "Clean" means no run of 3 the survey matched to the final table: some false alarms may be slips it missed (IIA pdf 311: two
  clean readings fire on the lines where a third slipped). Not looked at one by one.

- Not found: tables whose labels the rough layer does not give (Mappas pdf 2: 6 of 72 labels; Indisch pdf 263: a year column),
  pages whose text layer sits lines away from the print (Indisch), slips onto the second line of a wrapped label, small tables of
  Mulhall. A reading that slipped in many places (IIA pdf 236, 40 figures) leaves too few figures in place to judge: `--all` shows
  the run as weak.
- Of the 27 runs on tables as they stand two were looked at. Anuario 1923 pdf 22 is a false alarm (a brace group, '5.ª Aragón {
  Zaragoza / Huesca / Teruel': the table is right). Anuario 1943 pdf 118 prints the
  province codes a line below their names (Cáceres' 10 on Gerona's line, 48 under Vizcaya); the reading took them as printed, the
  table has them on the names' lines, and `check:slip` says so. Answered from the print, not undone.
- Why `check:place` was noise on Indisch: it judges single figures against their label's line in points, and that book's text
  layer puts labels up to a line from their figures (pdf 51: 'Lemahabang' and 'Plered' at one height); a skew fit then moves every
  figure. Runs only, position counted in rows, the fit trimmed from the median, and the 80% rule leave 11 runs.

## Reading in bands (R115)

`dig-a reread REF --bands N [--overlap K]` (src/diga/bands.py): the rough layer's printed lines of the region are cut into strips of
N lines, each sharing K with the next (edges half a line beyond, plus the page's tilt); the same reader reads each strip, told the
table's columns, with the table's column heads stacked above every strip but the first (R116; `pdf.jpeg_stacked`, the heads found as the region's top down to its first line of figures); the strips are joined where their shared lines agree (by figures, labels where a
line has none; a fragment cut at a strip's top passed over); of a shared line the version farther from its strip's edge is kept,
and where two strips give it other labels the page decides (the version whose figures sit on its label's line), else the earlier.
A strip whose shared lines disagree in label is asked once more with a line more above. The stitched reading is kept as one reading
(its method: strips, seams, the head, tokens), compared or adopted (`--adopt … --answers iNNN`), and looked at for slips at once. Before this
the mappas fold-outs were read in strips by hand (60 scratch elements on one page); `read --box` reads one region.

**Measured 2026-11-20** on 11 of the survey's slipped tables (csic `Qwen/Qwen3.8-27B`, as the slipped readings; the same box as the
slipped reading; 12 lines a strip, 2 shared; nothing written: scratchpad `r115/` bandev.py, restitch.py), against the table as it
stands (scan.py's measure: runs of 3+ figures equal to the table's a line away):

| table | slipped figures | wrong figures | rows (table) |
|---|---|---|---|
| Tabgencom pdf 66, 78, 84 | 21, 45, 52 → 0, 0, 0 | 25, 79, 54 → 4, 18, 4 | 80 (70), 86 (85), 97 (92) |
| IIA pdf 305, 395 | 11, 67 → 0, 0 | 32, 119 → 7, 42 | 60 (56), 56 (50) |
| IIA pdf 236 | 40 → 18 | 52 → 24 | 47 (36) |
| IIA pdf 328 | 58 → **120** | 78 → **161** | 78 (64) |
| FAO 1949 pdf 99, FAO 1952 pdf 88 | 18, 13 → 0, 0 | 46, 66 → 18, 24 | 38 (35), 73 (49) |
| Indisch pdf 344 | 30 → 0 | 36 → 6 | 56 (56) |
| Mappas pdf 6 | 20 → 5 | 20 → 12 | 21 (19) |
| all 11 | 375 → 143 (8 tables to 0) | 607 → 320 | |

- Strips slip too: on IIA pdf 328 (labels on the right, dense lines) three strips put their labels a line off their figures, and
  the stitched reading is worse than the whole page. The check runs on the new reading at once and says so; keep the better.
- Stitching leaves extra lines (a line read in two strips with other labels, a heading read twice): 6 of 11 have more rows than the
  table, so figures pair less (missing in the comparison: 325 → 564). The seams are listed in the method and printed.
- Cost: 98 calls for 11 tables (8-12 a table, retries included), 252k tokens in, 71k out, 60-140 s a table. One table (IIA pdf 319)
  failed on an empty strip (fixed since, not run again).

## Two readers on bands (R116, `dig-a agree`)

`dig-a reread REF --bands 12 --second paddle-vl` reads the strips with the vision model and with a local model of another family
(same family refused), keeps both readings, and prints `dig-a agree REF RID_A RID_B` (src/diga/agree.py; read-only). A figure is
**agreed on** (nothing recorded) only when both give the same characters (points, commas, sign, parentheses: R108) **and** its line is confirmed on
the page, **and** no sum over the agreed figures fails where it takes part. Line confirmed:

- on its label's line (slips.measure), or its line held by another figure that is, with its column in the strip not short of the
  page's figures; or, for both readers, the column in the strip holds as many figures as the page prints there;
- never when the strip's top seam slipped (`seams[].slips` in the method: a line both strips name alike whose figures one strip
  gives to another shared line); then the whole strip waits (a slip at a cut runs down a curved page). Lines are named by their
  own label (`bands.own_labels`): a label cell that repeats the line above (a group's name against a brace, a unit, 'Idem') and a
  prefix all the lines share are left out; a line that carries the same figures under its own name in the other strip holds; the
  line paired must sit where the overlap puts it, two lines off at most; lines of zeros pair nothing. On exact-copy strips of every
  stored table (7,968 seams) this finds 0 slips (judge 20261123T112350-judge-c3da measured 517 with whole joined labels);
- a figure the rough layer finds on another line is not agreed on unless the other reader's is found on its own.

The rest (differ, one reader only, line not confirmed, failing sum) goes to `dig-a crossread`, then the eye (AGENTS.md order of
evidence). Agreement says where not to look, never what is printed: nothing is recorded as checked against the print.

**Measured 2026-11-23** on the trial's 15 tables (3,902 figures; 12 lines + header; A Qwen3.8-27B on the CSIC gateway, B
PaddleOCR-VL 1.6; third readers GLM-OCR (Ollama) and HunyuanOCR 1.5 on the same strips; scratchpad `r116b/`). Wrong = differs
from the stored table, where the stored value differs from agreeing readers checked on a crop (2 stored errors found: anuario 1943
pdf 65 r035/c10, mappas pdf 18 r042/est_lot 2.239 for 2.230; 4 cells the crop leaves open, left out).

| variant | agreed on | wrong among them | to look at |
|---|---|---|---|
| A = B (trial's rule, rows paired by the stored table) | 86.3% | 29 (0.86%) | 13.7% |
| A = B + line check | 80.0% | 11 (0.35%) | 20.0% |
| A = B + line check + sums | 77.9% | 9 (0.30%) | 22.1% |
| A = B, the tool as built (bands.stitch, rows paired by the readers) | 87.3% | 117 (3.42%) | 12.7% |
| the same + line check + sums (`dig-a agree`) | 71.9% | 13 (0.46%) | 28.1% |
| A = GLM-OCR / A = HunyuanOCR | 72.9% / 67.8% | 46 / 6 | 27.1% / 32.2% |
| A, B + GLM two of three (+ lines, sums) | 81.8% | 39 (1.22%) | 18.2% |
| A, B + Hunyuan two of three (+ lines, sums) | 80.4% | 20 (0.64%) | 19.6% |
| A, B, GLM all three alike | 67.4% | 17 (0.65%) | 32.6% |

- Both readers read the same strip and are stitched the same way, so they slip together: through dig-a's stitch, 117 agreed
  figures were wrong (Mappas pdf 16 a whole strip a line off, IIA pdf 236 a curved strip, Tabgencom pdf 66 the last strip). The
  line check is what makes agreement worth trusting.
- What still passes: FAO 1949 raised keys run into figures (3: `3) 4` read 34 by both), both readers misreading one digit alike
  (Indisch pdf 184 138 → 188, Mappas pdf 16 81.736 → 84.736), Censo pdf 82 r019 (no labels: a line lost in both), IIA pdf 236
  r034 (curved).
- Third readers: GLM-OCR and HunyuanOCR read a strip well when they find its rows and columns (Censo pdf 82: GLM 100%, A 83%) and
  collapse when they do not (Tabgencom pdf 66: GLM 15%; Censo pdf 97: Hunyuan 3%). As a tie-breaker where A and B differ they
  settle more but add more wrong figures than they save (two of three: 9 → 20-39 wrong). Not used.
- PaddleOCR-VL's per-digit confidence (R113) on a crop of each cell where A and B differ (353 cells): the crop sides with A and is
  sure in 124 (3 wrong, 2.4%); with B and sure in 68 (16 wrong). Settling A + the crop would settle 3.8% more at a rate eight times
  the agreed one: not used for settling; it stays a pointer (`dig-a unsure`).
- Time per page (15 pages): A 13.6k tokens in, 4.4k out (2.9x a whole-region reading), about 58 s of calls (10 s with 6 at a
  time); B on the GPU 195 s; GLM-OCR 48 s; HunyuanOCR 62 s. The gateway is not billed per token.
- `--second` runs a command reader once per strip (PaddleOCR-VL loads each time); B's strips get the heads stacked above them too.
  A strip of B with another number of columns than its first is set aside by the stitch; B's columns are paired with A's by their
  figures (`agree.pair_columns`).
- End to end on a scratch copy (Censo pdf 203, 2026-11-23, 2.5 min): B 37 of 38 rows, but A only 29: `bands.read` cut 8 strips and
  set aside two of A's that gave 6 columns for 7 (the line-number column left out), and three seams shared no line. The trial cut
  strips from the table's own rows; the tool cuts from the rough layer's lines. The report says when a reading lost rows.

## Reconcile first (R154, `dig-a reconcile`)

A table is the readings reconciled, not one reading fixed (on 16 TDC units the units took one reading and corrected it, a picture before 933 of 1,041 corrections; an offline joint solve from the stored readings got 98.5% of the figures right against the base's 94.9%). The tool solves the puzzle as a proposal; the agent decides.

- **A proposal** is a cell where one value read closes an exact sum and no other value read does, even with another cell of the sum read otherwise (the joint test over the model's readings). A value no reader gives is never proposed: a misprint closes nothing and stays.
- **What supports it:** the families that read it at the cell (the vision model however often it read is one; the OCR engines one; the text layer one; another model reader one) and the sums. The book's own digits are said beside it but never named in the claim: their box counts as the cell's own word only where the OCR's word in it reads the table's figure, so with the value they read put in the cell they count for nothing, and a claim naming them lapsed at hand-in by its own correction, the print unchanged (the 4 accepted claims of the library that named them, all lapsed: TDC p550 r047/1872, p562 r009/1872, r021/1870, p563 r027/1870; a trial on p474-477 met six more). Alone they leave a proposal contested. **What speaks against it:** another family reading the table's figure (at the cell or on its line); a total in the sum settled as printed or a misprint kept, also on the part where a block's total stands; only a figure found on the line (under 4 digits or two digits off: often another figure of the line); one model reading alone against the table's own; the crop readers; a cut end; a figure printed beside the line; a claim dig-a's checker refuses. **Known:** a look, a person, a misprint kept, a note on the print, a stated limit: a new look decides, never a proposal.
- **Independence is measured, not assumed.** On each book's settled cells (a look, a person or a sum settled them) where the vision model and another family read alike and a third reader read otherwise: how often the two were wrong, by digit pair. Said beside every proposal another family contests, with its count, or "too few to say". The book's own digits were taught on settled cells: their measure overstates how apart they read.
- **Measured** (2026-12-01, replayed on the tables as their units found them, against the finished tables): plainly supported proposals accepted unseen. TDC 64, none proven wrong (one a cell the unit held `50?`); indisch 63, 3 where the finished table holds a third value; tabgencom 6, 1 the print keeps; fao-crops-1953 none (no exact sum closes with one value there). At most 0.06 wrong per 1,000 figures. Contested: TDC 198, 190 right; where the only objection was the OCR or the text layer reading the table's figure and the book's measured shared-misread rate was 90% or more, 68 of 68 right. The vision model and the OCR, reading alike where another reader read otherwise, were wrong in 6,671 of 24,061 settled TDC cells (a 1 where another read 4: 4,086 of 4,161), and in 55 of 5,377 on indisch.
- **The book's record** heads the proposals: how many corrections were reconciled with no look on the book, how many were looked at after, how many found wrong.
- **Accepted** proposals are recorded as reconciled, never as seen, with the claim (who read it, the sums) checked when accepted and again at hand-in, unless a look recorded on the cell reads its figure (the look then answers it); a contested one carries what was against it and the agent's reason. A review looks at every accepted contested one and a sample of the rest; `harness runs --time` gives the share found wrong.

A strip reading is suggested where more than 7% of a table's figures are left open (the short list and every failing sum, held or not) on a table of more than 20 lines: in the coordinator's study of 19 TDC pages it took badly read pages from 89.5% to 93.3% right and did nothing for clean ones. It is a weak sign (pdf 195, 32.8% wrong, leaves 1.4% open), so it informs and the agent decides.

## The model "corrects" misprints

- Seen on Mulhall (2026-11-12): a printed total 8,340,009 read as 8,340,000; a printed 1,9c0,000 read as 1,900,000. The reading becomes consistent with its sum, so `dig-a check` passes a figure the page does not print.
- So a passing sum proves only that the reading is consistent, not that it is what is printed. Compare every TOTAL and subtotal cell with a crop, whatever the check says; a total that closes exactly where the book is known to have misprints deserves a second look.

## The book's own digits (R135, `dig-a glyphs`)

A reader taught per book by arithmetic alone (`glyphs.py`): the digits of every cell of a believed sum that closes exactly are cut
from the scan and kept as the book's examples of its 0-9; a figure cell is then read by its nearest examples. It knows this book's
crossbarless 4 and its 9 with a closed tail because sums taught it, and it fails otherwise than a vision model or an OCR engine.
Evidence, never a decision: it writes no value and closes no doubt, and it has been wrong where it was sure.

**Commands**

- `dig-a glyphs BOOK`: whether the book has it, what it was taught from, how it read pages held out, what the looks recorded in
  the book showed where it read against the table.
- `dig-a glyphs CELL`: what it reads there, digit by digit: the digit, `sure` / `leans` / `unsure`, the sureness, the next nearest.
- `dig-a glyphs BOOK --sweep [--pages 30-37 42] [--leans] [--kind …] [--json]` (or `BOOK/pN[/PART]`): the figures it reads
  otherwise than the table holds, the most sure first, each with the box it was read in and what to look at. Kinds:

  | kind | the place |
  |---|---|
  | `mends` | a believed sum fails with the table's figure and closes with the one it reads |
  | `pair` | the sum closes with the table's figures and closes as well on what it reads in two of its cells (a line and its total misread alike) |
  | `agreed` | every reading of the cell agrees with the table |
  | `sum` | the sum closes with the table's figure only: a print that differs from the sum, or its own misread |
  | `differ`, `alone` | a reading of the cell reads as it does or another figure; no reading is kept |
  | `held` | a digit the cell does not show |
  | `key` | a raised, smaller character before the digits and one digit fewer at full size than the table has (listed last; a broken digit of a bilevel scan looks the same) |

**Teaching: who runs it, and what it costs**

- dig-a itself, before a unit, a refresh, a triage, a comments or a review run starts (`runner.execute` runs `dig-a glyphs BOOK
  --teach --if-due --no-read` under the run's token): when the book never was taught, or was taught from fewer than 200 pages
  and has a quarter more table pages since (`glyphs.due`). One process a book at a time (a wave's other runs wait and find it
  taught); a run that finds nothing due pays the start of one command. Nobody has to remember. The run's own tables are read
  when their evidence is first asked.
- Books with accepted units: their next run of those kinds teaches them. To have the `glyphs` items on `harness refresh-list`
  and the looks counted before that, the coordinator runs `dig-a glyphs BOOK --teach` once per book (it teaches and reads the
  whole book). It changes no table.
- `--teach` cuts at most 200 table pages spread over the book (each page drawn at the scan's own resolution, its tables' sums
  found, the cells of closing sums cut), reads every labelled digit by examples of other pages (five folds), then reads every
  table of the book and keeps the reads (`--no-read` leaves that to the first time each table is asked). Its time goes with
  the pages taught and their size (a 600 dpi page costs three times a 150 dpi one), divided by the cores it gets: it takes
  half the machine's cores, at most 8 (`--workers`: that many processes cut the pages, then that many threads read; numpy's
  and OpenCV's own threads are held to it), and beside other runs those share cores (3 to 10 times longer).

  | measured (32 cores) | teaching | reading the whole book |
  |---|---|---|
  | 8 cores, a free machine | tabgencom 41 s, TDC 63 s, fao-crops-1953 9 s | tabgencom (535 tables) 81-108 s |
  | 8 cores beside other runs (a load of 20-35) | tabgencom 70 s, TDC 93 s | tabgencom about 4 min (`--sweep`, with its findings) |
  | before its threads were held to its cores: numpy took all 32 and fought the other runs | tabgencom 170 s (coordinator), 389 s; about 500 s each beside the test suite (judge a8f5) | with the teaching: tabgencom 345 s, TDC 732 s |

- Teaching changes what a cell's evidence may say, so the kept checks of the book's units (`track`) are computed again once
  after it (a kept check reads `glyphs/meta.json`): the next `harness status` of a book with many accepted units pays the whole
  check once (600-900 s on tabgencom by `track.py`'s own measure).

- Afterwards a table is read when first asked, or when it changed: 0.2 s (tabgencom) to 1.3 s (a TDC page at 600 dpi), then
  kept (1 ms). Kept in the book's cache (the reader in `glyphs/`: `index.npz`, `meta.json`, `looked.json`; the tables' reads in
  `glyph-reads/`, which a kept check may write and stay kept: `track.PURE_CACHES`), or all of it under `DIGA_GLYPHS_DIR` (a
  library read without writing to it). `DIGA_GLYPHS=0` turns it off. numpy, cv2 and pymupdf only; no GPU.

**In a cell's evidence** (`readings`, `crossread`, `issues REF`, a doubt's words, `hold`, `decide`)

- "the book's own digits read 4,523 as the table has it, sure of every digit", or "… cannot cut this cell (why)", or, where it
  reads against the table: "the book's own digits read 4 at digit [1], where the table has 1, sure (next nearest 1): evidence,
  never a decision." followed by what is measured for that kind of place, never its share right on held-out digits (those are
  the easy cells, judge a8f5):
  - against a sum that closes with the table's figure: how often it did so, sure, on this book's held-out cells of closing sums
    (arithmetic was against it in every one: its own misread, or a print that differs from the sum);
  - a pair, a sum it mends, a place no sum checks, a digit the cell does not show: said as such, "not measured" where it is not;
  - what the looks recorded in the book showed at such places is not in the line (a count that moves as the book is worked would
    have every unit's kept check computed again): `dig-a glyphs BOOK` says it, counted whenever the whole book is read
    (`glyphs.tally`, `looked.json`): corrections made after a look to the digit it reads, against looks that read the table's
    figure where it reads another. A look can be wrong too.
- The box is said when it is not the cell's own traced word: `near` (the word in it is one digit off the table: it may be the
  neighbour's), `traced now` / `near now` (the table is not pinned: dig-a's matcher placed the box for this reading).

**What it changes in the rules, and only this**

- It is one more reading of the cell (`aligned.readings_of`), of the family "the book's own digits", and only where its box is the
  cell's own word (traced; for a held cell, a word that reads the digits the cell shows). It gives the digits it is sure of: a
  place it is not sure of is `?` where the cell shows no digit or it reads another than the cell shows, and such a reading says
  nothing of that place (where it reads the cell's own digit, unsure, the digit is kept: nothing rests on it).
- For "a digit on record" (R132, judge 89c1) it and the OCR's word are one witness, not two families: both read the same box, and
  a box on the neighbour's line gives both the neighbour's figure. With the vision model, or with the table's own figure, it is a
  second family as any reader. Alone it puts nothing on record, and it is no veto on a record.
- A figure it reads otherwise, sure, is a value in question for the sums (the joint test of R131): a sum that closes on it too
  settles nothing alone ("arithmetic does not settle it alone …").
- A value that stands on a closing sum is not "settled by a sum" where it reads another digit there, sure: the bulk settle skips
  it and says why. That only asks for a look; a look recorded on the cell that reads the table's figure settles it as before.
- Refresh kind `glyphs` (R64): for accepted units, the figures it reads otherwise and is sure of, until a look is recorded that
  reads the table's figure. A look made before the book had this reader did not have its evidence: its cell is listed once
  more, with the look said (a person's reading holds whenever it was made).

**What it refuses, and what a book needs**

- A page is never read by its own examples; the cells of a pair are left out of the examples.
- Refused, with the reason: a box whose word reads another figure (a held cell's too); pieces and the page's pitch that disagree;
  a figure it would read two digits off the table (one, for a held figure); a key or a tall mark in a figure whose digits do not
  separate; digits after a space that are no group of three (`numfmt.same_spacing`: '1 98' is not '198').
- A book needs: sums that close on 2,000 digits or more (40 of each); word boxes on its figures (`dig-a ocr`, pins or not); for
  cells whose digits touch, digits on one pitch (else only cells whose pieces separate are read). A figure the table holds plain
  and the page prints in groups of three is cut as printed. A book that cannot is told why (`dig-a glyphs BOOK`).

**What "sure" is (R138)**

- A digit is `sure` from the sureness at which, on pages held out, it was right 999 times in 1,000 AT that sureness (bins of
  3,000 digits, per kind of cut), and never under 0.30. It was 99 in 100, which printed "sure" from 0.20-0.22.
- Why: "sure" is asked where it reads against the table or against a reader. A table is wrong at about one digit in a
  thousand, so a reading against it at a sureness where this reader errs once in a hundred is a false alarm more often than not.

  | sureness | TDC held out, wrong | tabgencom held out, wrong | TDC: looks at 19 plain cells it read against the table (the book's step) |
  |---|---|---|---|
  | 0.20-0.25 | 11 of 872 (1.3%) | 4 of 926 | 0 of 4 right under 0.30 |
  | 0.25-0.30 | 6 of 1,544 (0.4%) | 5 of 1,708 | |
  | 0.30-0.35 | 3 of 3,067 (0.1%) | 4 of 2,934 | 15 of 15 right from 0.30 |
  | 0.35-0.40 | 4 of 5,770 | 2 of 5,044 | |
  | 0.40 and over | 14 of 158,888 | 2 of 69,476 | |

- The lines it gives (pieces / pitch): TDC 0.33 / 0.35, tabgencom 0.37 / 0.44, censo-ejidal 0.40 / 0.44, Mappas 0.30 (the
  floor). `dig-a glyphs BOOK` keeps the table by sureness (`meta.json`: `held_out.by_sureness`, with the places another reader
  had misread).
- Teaching also counts which digit the other readers read for which, at every place a closing sum fixes (`confused`: the
  vision model, the OCR, both together). tabgencom, both: 4 read as 1 at 16 of 6,912 places, no other pair over 2. TDC: 4 as 1
  at 185 of 17,000, 9 as 0 at 47. Mappas: 6 as 0 at 14, 9 as 0 at 11. What a digit "on record" is worth against a sum
  ([review.md](review.md), R138).

**Measured** 2026-11-27 on the real library (read only), each book's reader taught from the book itself. The four first lines
with the sure line of R138; the last two before it (sure at 99 in 100):

| book | taught from | held out, digits right | sure of | right when sure | where another reader had misread |
|---|---|---|---|---|---|
| tdc-fr-1867-1876-p1 (600 dpi bilevel) | 172,505 digits, 189 pages | 99.9% (by symbol block) | 96.5% | 99.99% | 98.3% of 2,633 places (sure of 1,977: 99.4%) |
| tabgencom-fr-1928-p1 (150 dpi grey) | 81,262 digits, 185 pages | 99.8% | 88.1% | 99.996% | 98.2% of 543 (sure of 335: 99.4%) |
| mappas-brasil-1841-42 | 38,284 digits, 170 pages | 99.6% | 88.6% | 99.99% | |
| censo-ejidal-mx-1935 | 66,402 digits, 99 pages | 99.7% | 89.9% | 99.99% | |
| fao-crops-1953 | 3,357 digits, 49 pages | 99.9% | 84.8% | 100% (of 2,843) | 99.5% of 190 |
| indisch-verslag-1940 | 142,652 digits, 153 pages | 99.8% | 98.7% | 99.99% | 96.8% of 463 |

- These are the easy cells: sums that close, which readers mostly had right, the cells it would refuse and the pairs left out.
  On TDC whole 15-page blocks are held out together (its scan is JBIG2 with shared symbol dictionaries).
- Where it reads against the table, by looks on the print (the author's and judge a8f5's, about 60 cells in two books): against
  readings that all agree with the table it was right on about 10 of 11 told (TDC's crossbarless 4s, tabgencom's narrow 4s typed
  as 1); against a sum that closes with the table's figure, on 3 of 7 told (right where the table holds the arithmetic and the
  print another: tabgencom p173 19.037, TDC p116 1,721,976, p254 192,414; wrong on broken digits and on a box on the neighbour's
  line).
- TDC pdf 24-25 (taught without the worked pages): of 37 cells where every reading agreed on another figure than the settled one
  it reads the settled figure on 27, the readings' on 5, refuses 5. One of the 5 is the settled value's fault: r003/1876 was
  settled 1,249 to close its sum where the print has 1,219, and r005/1876 holds 4,810 where the print has 4,840.
- tabgencom: of 459 sum-fixed cells a vision reading had wrong it reads the stored figure on 442 (57 of 57 fours read as 1);
  where every vision reading was right it reads another digit, sure, on 20 of 29,738 cells.
- fao-crops-1953 can have it and gets little from it: its errors are raised keys and shifted lines, not digit identity. The sweep
  lists 2 figures and 4 cells that hold a raised key as their first character, in 25,567 figure cells.
- Cannot have it: crockett-trig-1896, hertslet-africa-1896-v1, iia-1933-34 (no believed sum that closes). mulhall-dictionary-1899
  has it on cells whose pieces separate only (its figures are not on one pitch).
- The catch-up's price: 217 cells nobody looked at over tabgencom's accepted units (judge a8f5 counted 201: 1.6 looks a unit), 19
  on TDC's accepted pages; and the cells an agent looked at before the book had this reader and read as the table: 112 on
  tabgencom, 13 on TDC (5 on its accepted pages). Of those, by the author's reading of crops shown without any figure: TDC, all
  13: the print shows the reader's figure on 6 (pdf 24 r003/1876 1,219, pdf 29 r046 496,987, pdf 33 r025/1870 878,052, pdf 35
  r045/1867 1,854,744, pdf 37 r025/1869 146,591, pdf 24 r007/1868 58,360: four of them corrected to close a sum where the print
  has another digit), the table's on 2 (broken digits), 5 not told; tabgencom, 12 at random (150 dpi, worn): the reader's on
  about 6, the table's on 3, 3 not told, none of them firmly.


## Characters a reader could not make out (R113, `dig-a unsure`)

`dig-a unsure REF[/ROW[/COL]]` names the figure cells where a reader was unsure of a character, in words: "PaddleOCR-VL read
'1 945 159': the 6th digit 5 at 83%, 3 at 16%". Where to look (reread on a smaller crop, then look), never what to write; nothing
is written to the book. A doubt raised from it takes `--why reader-unsure`.

- PaddleOCR-VL 1.6 (the HF copy PaddleX keeps, run with transformers >= 5: `workers/vl_chars.py`, interpreter `DIGA_CHARS_PYTHON`
  or `~/hunyuan-venv/bin/python`) reads a tight crop of each pinned cell ("OCR:") under the GPU lock and keeps each character's
  probability and the four others it weighed. Digits are one token each. 0.1 s a cell; a table of 278 cells in 34 s. Kept in
  `cache/<slug>/chars/`.
- A place counts when the characters weighed instead that would change the figure add up to 0.10 (`--at-least`): another digit, a
  letter or mark in a digit's place, or ending the figure early ("nothing more"). A thousands gap written or not is not counted.
- The page OCR's confidence in the cell's word (kept by `pin`) counts under 0.80 (`--below`); `--words-only` needs no GPU.

Measured 2026-11-20 on 492 figure cells of 14 books: 166 corrected by an agent who saw the print (the first reader was wrong; 9
books) and 326 never touched (14 books); PaddleOCR-VL on the cell's crop, the stored page OCR on the same cells.

| flag | wrong cells caught | right cells flagged |
|---|---|---|
| VL doubt >= 0.02 | 46% | 19% |
| VL doubt >= 0.05 | 39% | 15% |
| VL doubt >= 0.10 | 32% | 12% |
| VL doubt >= 0.20 | 22% | 9% |
| VL doubt >= 0.30 | 15% | 5% |
| page OCR (PP-OCRv5) word conf < 0.90 (149 wrong, 213 right cells with a word) | 21% | 13% |
| page OCR (PP-OCRv5) word conf < 0.80 | 4% | 6% |

- AUC: VL doubt 0.72 on the stored cells (0.76 on its own misreads); page OCR confidence 0.63 (PP-OCRv5) and 0.61 (RapidOCR) on the
  stored cells, 0.77 and 0.73 on their own misreads. The OCR's confidence says where the OCR erred, hardly where the first reader did.
- Where PaddleOCR-VL read the same wrong digits as the first reader (51 cells; crossread would call them AGREE), it was unsure on 13 at
  0.10, against 21 of 292 right cells it agreed on (7%). Leaving out raised footnote keys and boxes that took in a neighbour (FAO 1952,
  IIA), 7 of 13 digit misreads both readers made were flagged (none of the 3 of Anuario 1943) (censo 1 945 159/139, IIA 9.241/9.240, Indisch 823684/828684, Mappas
  50/59 and 70/79, Tabgencom 505.915/505.945 and 12.960/12.060).
- Where VL was wrong and unsure (46 cells), one of its alternatives at the unsure place gives the printed figure on 18.
- Not caught: raised footnote keys read into the figure (FAO 1949: no digit doubt, the model is sure of the digits), and figures of
  another row (Anuario 1943). On a hard page the flags are many: IIA 1938-39 pdf 332, 50 of 275 figure cells.
- The model's answer depends on the image: a JPEG and a PNG crop of the same cell gave 9.241 and 9.247 for IIA's 9.240.
- Scripts and data: session scratchpad `r113/` (sample.py, vlprobs.py, analyse.py), not kept.
