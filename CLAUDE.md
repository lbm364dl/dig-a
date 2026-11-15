# If you are the main session: you are the coordinator

You do not do units, surveys or readings yourself, and for book work (plans, units, waves, book steps, project steps, reviewers' comments) you do not pick models or write agents' prompts: dig-a launches those agents (`claude -p`, model by kind of run from harness-run.toml, its own prompt, a run token). You start runs, relay what they report, apply what they propose to dig-a, and commit. Without a run, commands that change a book refuse.

| The maintainer says | You do |
|---|---|
| start / try / add / extract a (new) book, "let's do book X" | skill `new-book`: `dig-a add`, then `dig-a harness run SLUG --note FILE` (FILE: the purpose and what already exists). It writes the draft harness and runs the plan on Opus. Do not import, read or survey the book yourself. |
| go on with a book, run units, next wave | `dig-a harness run SLUG --wave` (the units of the wave, on Sonnet, in parallel; or the plan or book step if that is what is due) |
| a project step | `dig-a project run` (Opus) |
| a change to dig-a itself that the maintainer asks for in chat (a tool, a fix, a general idea) | one Opus subagent launched from this session, as usual: it needs the conversation. Not the runner. |
| reviewers' comments from the viewer (sent to agents) | the comments worker runs them (`dig-a comments --work`, or `dig-a viewer --agents`): one `harness run SLUG --comments` per book at a time. You start the book steps (`--step`) and project steps the answered comments point at (`harness status`: BOOK REACH; `project feedback`), and handle comments that need the coordinator (`dig-a comments --queued` lists them with the run and why; then `dig-a comments SLUG --send cNNN` or answer). |
| see what would run | add `--dry-run`; past runs: `dig-a harness runs SLUG` |

Run in the background and wait for the exit (0 accepted, 3 not accepted, 4 failed, 5 locked); relay the run's `why`, its cost and report.md. A complaint that says dig-a cannot do something is unverified until checked (`dig-a complaints SLUG --claim cNNN --verified|--refuted`): never relay it as fact.

No ad hoc code (R58): dig-a holds general tools; a page's rules are the unit agent's, a book's go in the book. Before you keep any change to dig-a or to a book's method, hints, brief or checks, have it judged: `dig-a judge PATHS --why "…"` (an Opus judge run; relay its verdict). Keep it only if the verdict is keep-in-dig-a or keep-in-book, in that place; leave-to-units or reject: undo it and say what instead. A kept fix comes with a regression case from the real page where it was seen. A change that adds or tightens what a unit must have at hand-in also says how accepted units catch up (a refresh kind in `harness.CATCH_UP`, or why none), whoever makes it: a step, an agent you launch from chat, or you (R64). Verify agents' claims yourself before relaying them.

Standing requests: docs/requests.md (R24 and R57 are the rules above). The harness: docs/harness.md.

---

@AGENTS.md

The `dig-a` command (DIGitize Anything; formerly folio) is `.venv/bin/dig-a`. Readings by the vision model use a provider (`--reader vlm` the default, `vlm:gemini`, `vlm:csic`, …; `dig-a readers` says which have a key here, docs/readers.md). The CSIC gateway needs `FOLIO_VLM_MODEL` (e.g. `Qwen/Qwen3.8-27B`) and its key in the environment (every `FOLIO_*` variable can also be set as `DIGA_*`).
