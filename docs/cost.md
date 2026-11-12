# Cost (R39)

`python -m folio.cost …` (after the integration patch: `folio cost …`). `--json` on every subcommand.

| command | shows |
|---|---|
| `scan` | parses the transcripts (cache: `library/cache/cost/`, keyed by size and mtime) and writes every book's `costs.jsonl` |
| `runs [--today\|--since D --until D] [--all]` | one line per agent run: kind, model, wall, tool calls, tokens, USD, week % |
| `units BOOK` | one line per unit; writes `library/sources/BOOK/costs.jsonl` (derived, regenerable) |
| `books` | per book: done units, pages, units/overhead/other runs, $ per done unit and per page, vlm calls |
| `today` (or `--since/--until`) | totals by kind of run, split, per-book median and spread, per-account week share |
| `calibrate [--percent P --at T] [--account A --plan P]` | logins, `/usage` readings, $ per 1% per account |

## What is measured

- **Agent tokens:** each assistant message's `usage` in `~/.claude/projects/*/*.jsonl` and `*/subagents/agent-*.jsonl` (`FOLIO_TRANSCRIPTS` to change). Deduplicated by message id (one message is written once per content block). Kinds: input, cache write 5 min / 1 h, cache read, output.
- **Price:** API list price per model and kind, table `PRICES` in `src/folio/cost.py` with its source and date. Haiku 5.5 uses its long-prompt card above 100K.
- **Wall time:** first to last message of a run; per unit, claimed to done. `active_s` leaves out gaps over 10 min.
- **Tool calls:** `tool_use` blocks. They match the task notifications' `tool_uses` exactly.
- **VLM:** readings with `method.reader = vlm` and `method.usage`; skims are counted without tokens. Free on the CSIC gateway: calls and tokens only.
- **Local time:** `sec` in the words cache (per engine and device), the layout cache and `pin.json` (`look.sec`).

## How it is attributed

- **Run → agent name:** `FOLIO_BY="…"` in the run's prompt, matched to harness events' `by` after dropping ` for NAME`, within the run's time span.
- **Unit window:** `claimed` → `done`/`released` of that unit, or the agent's next claim, or the run's end. Messages in a window go to the unit.
- **Overhead:**
  - `startup`: before the run's first `harness next`.
  - `book_step`: from the last unit's end to the agent's `improved` record.
  - `project_step`: the same, for `project_improved`.
  - `between`: everything else (reports, idle).
  - A unit gets the run's overhead in proportion to its wall time.
- **Runs with no unit:** `project step`, `fix/tool/trial` (named for its one book if its prompt names one), `coordinator` (the main session), `plan`.
- **VLM:** a reading of the same book, made inside a window, by the same agent or on the unit's pages.
- **GPU:** a cache record of the unit's pages timed inside its window.

## Weekly-limit share

- `/usage` shows only a whole percent. Readings come from the transcripts (every `/usage` run) and from `calibrate --percent P --at T`.
- **Accounts:** a `/login` is machine-wide; the account is the address in the context that follows. Accounts are stored as `acct-<sha1[:8]>`, never as addresses. Each account is its own series.
- **Rate:** $ per 1% = the API-equivalent cost on that account between consecutive readings in the same week ÷ the percent gained. Readings from the last 14 days only (`FOLIO_COST_CALIBRATION_DAYS`).
- **Range:** each difference counts ±1 for the rounding. The interval rates are shown too.
- **An account with no readings:**
  - With a recorded plan (`calibrate --account A --plan max20|max5|team-premium|team-standard`): the published outside range in `PLAN_PRIORS`.
  - Without one: the calibrated accounts' rate, marked `borrowed`.

## Limits

- **API-equivalent is not what the subscription meters.**
  - 2026-11-12, acct-03b97953: $15.6 and $19.6 per 1% on Sonnet-heavy intervals; $5.8 on an Opus-heavy one.
  - Either Opus weighs more per dollar, or the account was used elsewhere (claude.ai, another machine). Readings taken at the edges of a pure-Sonnet or pure-Opus stretch would tell which.
- **Use the transcripts cannot see:** another device, claude.ai and Claude Desktop. It makes $ per 1% too low, and so the shares too high.
  - From the week's start to the first 28% reading, this machine spent $188 on that account: $6.7 per 1%, against $13 measured. Roughly half of that 28% came from elsewhere.
- **Caches keep only the last run:** words, layout and pin. An earlier OCR of a page is lost.
- **Not in the readings:** failed VLM calls, and the pin's second look.
- **Not attributed to a unit:**
  - the coordinator session;
  - runs with a missing `FOLIO_BY`;
  - a unit's `done` logged twice;
  - benchmark and recheck reads at a step (shown per book as `vlm_calls_outside_units`).
- **`subagent_tokens` in task notifications** is the final context size, not the tokens used. A 6-unit French run shows ~465k there and processed ~129M tokens, mostly cache reads.

## Calibrate

1. Run `/usage` in Claude Code at the start and end of a wave. Both readings are picked up from the transcript.
2. A reading made elsewhere: `python -m folio.cost calibrate --percent 58 --at "2026-11-12T18:29"`. Add `--account acct-…` if the login then is not this machine's.
3. Record each account's plan once: `python -m folio.cost calibrate --account acct-… --plan max20`.
4. Two readings in one week give a rate. More readings narrow it.
