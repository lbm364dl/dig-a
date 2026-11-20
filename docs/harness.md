# Harness

Two levels, so no one has to remember the loop.

- **Project harness** (`dig-a harness`, the same for every book): hands out one unit per agent with its brief, accepts a unit only when checks pass, and after each wave refuses new work until an improvement step is recorded.
- **Book harness** (`library/sources/<slug>/harness.toml`): units, method, brief, what "done" means, wave size.

## Runs: dig-a launches the agents (R57)

A chat session does not pick who works, on which model, with which prompt. It starts runs and relays what they report.

| what | command |
|---|---|
| a new book, or the next thing due (plan, unit or book step) | `dig-a harness run SLUG [--note FILE]` (writes the draft harness if there is none) |
| the next wave, in parallel | `dig-a harness run SLUG --wave [--n N]` |
| one unit; a book step; a refresh | `dig-a harness run SLUG UNIT`, `--step`, `UNIT --refresh` |
| the reviewers' comments queued for a book | `dig-a harness run SLUG --comments`; started by the comments worker (below, R63) |
| the project step; a change to dig-a | `dig-a project run`, `dig-a project run --task FILE` |
| what would run, launching nothing | add `--dry-run` |
| past runs | `dig-a harness runs SLUG` |

- **Model, effort, budget, time limit** per kind of run: `src/diga/harness-run.toml` (plan, project, tool: Opus; unit, refresh, step, comments: Sonnet). `library/harness-run.toml` overrides any key.
- **The prompt is dig-a's:** fixed rules (appended to the system prompt with AGENTS.md; CLAUDE.md is not loaded) and the brief `harness next` prints. `--note FILE` adds the coordinator's context (purpose, what exists).
- **What a run may touch:** `claude -p --permission-mode dontAsk`. File edits only in the book's folder, the run folder and /tmp (project and tool runs: the repository); no git commit, push or reset; no web.
- **A run folder** `library/runs/<slug>/<run id>/`: run.json (kind, unit, model, session id, tokens, cost, exit, why), prompt.md, system.md, transcript.jsonl, stderr.log, report.md. Transcripts are not in git.
- **A lock per unit.** The runner claims the unit (`claimed` with the run id) and the agent finishes with `harness done` itself. A run that ends without it gives the unit back, with why.
- **Exit codes:** 0 accepted, 2 refused to start, 3 ended not accepted (the last refusal is printed), 4 the agent failed (no result, budget, time), 5 the unit is locked.
- **The run token.** The runner sets `DIGA_RUN`. Commands that change a book refuse without a running run for that book; in a unit run, also on another unit's pages or units. Without a harness, a book takes only `add`, `fact`, `harness init`, `harness run` and reading commands.
  - Gated: read, reread, import, batch, adopt, compare, recompare, vote, text, ocr, layout, pin, repin --run, fix, hold, amend, confirm, decide, flag, check, numbers --set, note, key, drop, retire, rename-column, name, reasons --issue, cite, refs --add/--withdraw, structure --apply, role, span, header, anchor, map-add, map-from, map-resolve, notes --add, record, left-out, comments --answer, complaints --file/--fixed/…, benchmark, reading-trial, identity --flag, explain-sums/pin-fit/pin-noise --write, figures --shows/--number/--caption, coverage-note --add/--confirm/…, ask --answer, harness next/done/release/improve/refresh, project improve. Any command not listed as free is gated.
  - Free: add, fact, numbers (without --set), sources, status, map, show, view, sheet, skim, page, find, readings, quality, coverage, trace, issues, log, diff, export, stale, render, lessons, progress, cost, review, viewer, publish, reviews, map-check, gazetteer, figures, ask and refs without their writing options (refs: `--add`, `--withdraw`), `harness init/status/brief/refresh-list/recheck/run/runs`, `project status/feedback/run`, `complaints --claim`.
  - The maintainer's escape: `--as-maintainer "why"` (or `DIGA_MAINTAINER=why`), recorded in library/runs/maintainer.jsonl. A run may not use it. The test suite uses it (tests/conftest.py).

## Until nothing is left for an agent (R89)

Units are run once; what they leave (doubts, figures the OCR reads otherwise, misprints kept, open complaints) must not wait for a person when an agent could settle it.

`dig-a harness run SLUG --until-settled [--units N] [--rounds R]` (code: `src/diga/settling.py`):

1. Runs N more units first (waves, with the steps the harness asks for), if asked.
2. Brings up to date every accepted unit that is behind dig-a as it stands now (what `harness refresh-list` lists: structure, references, pins, placement and the rest), by a refresh run each, four at a time. So a book extracted some time ago is first given what today's dig-a gives a page, and is then judged. `--no-catch-up` skips it.
3. A round:
   - dig-a lists what is left on the accepted units' pages, by class, with every cell and its page (`round-N/leftovers.json`), and the open complaints. Each page is listed once, however many units own it (a unit across pages beside the units of the pages): an entry counts once in the class's count and the total; the class's `units` gives it to every unit that owns its page (the triage chooses), its `shared` and the cell's `units` say which entries lie on pages several units own. Before (no `counted` in leftovers.json) an entry was counted once per unit: tabgencom 1928 round 1 listed 1 312 entries for 978.
   - A **triage** run (Opus, changes nothing) looks at real cases of each class at the print and places it:

     | who | what happens |
     |---|---|
     | book | a refresh run of each unit named, with the triage's task as its note |
     | dig-a | a tool run makes the general change in a copy of dig-a's code of its own (a git worktree without the library; it changes no book), so the round's changes run at the same time (the copies stand outside the repository, `~/.cache/dig-a/code`, and a stopped loop's copies are cleared at the next start, while a running loop's are left to it: each copy is marked with its loop and process; a copy that goes while its run works ends the action saying so, or its run's patch left in the run folder is put on a fresh copy); the tests must pass there (tests that read the library see none in a copy and count only in the last, whole run) and a judge must say keep-in-dig-a; kept changes are then brought into the repository one after another and the tests run once on the whole; then the units named are refreshed |
     | person | listed at the end with why only a person can settle it |
     | coordinator | listed at the end (the viewer's page, a rule for every book) |
   - The first 4 `book` and `dig-a` actions are run.
   - **Sooner.** For each of them the triage also says what would have made the unit's own agent settle it before handing in. A rule for this book (`sooner`) is folded into the book's instructions by a book step after the round's refreshes; what every book needs (a hint every unit gets, a hand-in check) is part of a dig-a action.
4. It stops when a triage names nothing for `book` or `dig-a` (exit 0, "settled"), when the rounds run out, or when two rounds in a row leave as much as they found (exit 3; the two counts of a round are compared counted the same way, once per unit when one of them was made the old way, so a fall that is only the new count is not progress).

- What was tried and how it ended is kept in `library/runs/SLUG/settle-history.jsonl` and shown to every later triage.
- The loop's folder (`library/runs/SLUG/<time>-settle/`) holds `loop.json`, each round's leftovers, triage, tasks and changes, and `settled.md`: the rounds, then only what is left for a person and for the coordinator.
- Nothing is committed. A change to dig-a that was kept is in the working directory with its judge's run id in `settled.md`; one not kept leaves its patch in the round's folder (`change-N.diff`).
- What is left is counted by dig-a as it stands on disk (a new process each time), and as the viewer counts it: misprints kept and notes on the print are its record, not waiting.
- A change to dig-a is measured with `dig-a over SCRIPT` (the script's `each(el, st)` over every element of the library on all processors; docs/commands.md).
- `--dry-run` prints what is left now and starts nothing.

### The unit's own loop: a reviewer that did not do it (R89)

The hand-in check is mechanical: it sees that every doubt has a decision, not whether the doubt was needed. So after a unit is accepted (`harness run SLUG UNIT`, `--wave`):

1. dig-a lists what the unit leaves for a person. Nothing left: no review.
2. A **review** run (Opus, changes nothing, a new context) looks at each entry on the print and at the evidence the book offers, and says `settle` (with the evidence and the claim), `look-again` (the reason or the value contradicts the print or the arithmetic; a block that does not close and has no doubt) or `person`. A reading of a crop that differs from the typed value is not a finding by itself.
3. `settle` and `look-again` findings go back to the unit as a refresh run with the findings as its note. The settling goes through dig-a's commands, which check the claim.
4. A second, last review of the units worked again (it is told what was sent back before).

- Settings: `[review] after_unit`, `passes` and the model in `harness-run.toml`. `DIGA_NO_REVIEW=1` runs units without it.
- The book loop above sees what only shows across units; this one catches a unit's own cells while the pages are fresh.

## How a book harness is built

`dig-a harness run SLUG` writes a draft whose only unit is `plan` and runs it (or `dig-a harness init SLUG` writes the draft alone). The plan run does the survey: map, anchors, layouts, at least two ways of reading tried and measured on real pages, units listed, method and brief written. `dig-a harness done SLUG plan` accepts it only when the map has entries, every unit has pages, every method named in `[plan] tried` has a measured result in `method/experiments.toml`, and the brief exists. Until then no other unit is handed out.

A plan handed in from 2026-11-14 must also hold up (R57; accepted plans are not rechecked):
- every trial page (the plan unit's pages, the pages its experiments name) is settled: each element has a base, each open doubt a decision;
- each tried experiment has pages (`pages = […]` or "pdf N" in its test), numbers in its result, and a cost (`time`, `calls`, or a time or call count in the text);
- every pdf page is in exactly one unit or recorded as left out (`dig-a left-out`); pages two units split are listed in `[plan] shared = […]`;
- every volume and part of the map has an anchor, or `[plan] no_anchor.mNNN = "why"`;
- the report says which lessons of other books were adopted, tested and rejected.

## The page's structure, always (R61)

Every unit handed in (`harness done`, a trial) must have every element with content on its pages part of an item: the things a reader names and would look up or cite (a dictionary entry or article, a table with its halves, title and footnotes as parts, a section, a list; the running head and page number are an item of kind `page`). Like names and coverage it is part of what an extraction is, so no book can switch it off: there is no `[done] items` key (`items = true` in an old harness.toml is ignored; `items = false` is refused, by `harness next` and `done`, until the line is removed).

- Items are map entries (`dig-a map-add SLUG --kind KIND --title "…" --pdf-pages N … [--parent mNNN] --basis "…"`); an element says what it is part of with `dig-a part REF --of mNNN --as ROLE [--continues-from PDF | --continues-on PDF]`. Items sit in items (`--parent`: small tables in the article that holds them) and go on over pages (one item with all its pages). Two items for one printed thing (a table mapped twice): keep the complete one and drop the other, `dig-a map-set SLUG mNNN --same-as mMMM --reason "…"`; what was part of it is shown in mMMM ([commands](commands.md)). Which items a page holds is the unit agent's to decide (R58); the brief gives the idea and the commands.
- A part can be a block of an element's rows, where the print names one (a good with its countries and its total, a country's block in a table): `dig-a part REF --rows r001-r004[,r010] --of mNNN --as ROLE` (event `rows_part_of` on the element; a row is in one such item at most, overlapping ranges are refused; `--rows … --none` takes them back; rows in no range stay parts of the element's own item). Many at once: `dig-a part REF --rows-from-roles ROLE --kind KIND [--parent mNNN] [--title-col COL] --dry-run`, one item per block beginning at each row recorded with that role (`dig-a role`) and running to the next, titled by that row's words, inside `--parent` (default: the element's item). The viewer shows such items one level down: opening the table's item outlines its blocks, opening a block shows its rows' cells and the table at its first row. Optional structure: hand-in asks only that every element is part of an item, so the refresh list has no kind for it (nothing for accepted units to catch up on).
- Units accepted before this are not reopened or failed: a recheck or a refresh's hand-in holds a unit to the structure only if its `done` event says `structure` (written by `harness done` since the check). Their missing structure is the `items` kind of the refresh list (below).
- The viewer opens a page on its items; an element in no item (a page done before items) is shown as a top-level thing of its own, so every page opens the same way (docs/requests.md R61).

## Printed references, wherever they lead (R69)

Every unit handed in must give every printed reference on its pages a target: each footnote mark of its tables (as the reading recorded it), each reference dig-a finds in its text (R56), and each the agent recorded while reading ("See notes at end of table", "(continued)", "see Table 12", a key printed once). A target is a footnote line or element wherever in the book it is printed, a page not extracted (a link is enough, with why), another work, or none with why and what was looked at ([citations](citations.md)). Like the structure it is no book's option: `harness.refs_bound`, the `done` event says `refs`.

- What is extracted: what the unit's pages cannot be read right without (the notes of its figures, a key of its symbols, a continuation's shared header, an equation its text uses), as a small element on its own page; the rest is linked. Never the pages around it.
- **Page ownership.** A run may change only its unit's pages, and also the elements on other pages that references recorded on its pages name (`dig-a refs REF --add … --to pN/ELEMENT` first; the gate, `runner.gate_check`, allows exactly those elements). Such an element is held, at the unit's hand-in, to the unit's element checks (open doubts, name, placement, part of an item) when the unit made it while it held the unit; one another unit made is that unit's to answer for. It is an ordinary element of its page: the unit owning that page (later, or already accepted) finds it listed in its brief as made for a reference from elsewhere ("keep it, do not make it again"), its page holds an element, its lines count as held, and it is checked as any element of the page. A page in no unit or left out is no different: the element is just there.
- `dig-a refs SLUG --unit UNIT --open` lists what has no target yet; hand-in refuses the rest with where notes usually are (the end of the table, the foot of its last page, a notes page of the section) and the commands.
- Units accepted before are not failed: their gaps are the refresh kind `refs` (below).

## Claims about dig-a

- A complaint scoped to dig-a that says dig-a lacks or cannot do something is a claim. It is shown as **UNVERIFIED** (`complaints`, `project feedback`) until someone checks it against the code and docs.
- To record the check: `dig-a complaints SLUG --claim cNNN --verified "how"`, or `--refuted "why" [--in-part]`. A claim refuted in part stays open for the part that holds.
- `harness:` lines that read as such a claim are marked in `project feedback`.

## How it improves itself

- Every unit's report has a line `harness: …` saying what in the harness, brief or checks was wrong, missing or in the way.
- `dig-a harness status` lists those lines since the last improvement step.
- `dig-a harness improve` is refused if reports said something about the harness and neither `harness.toml` nor its brief changed since the wave began, unless `--harness-unchanged-because "…"` says why.
- What should change for every book (this file, the code, `AGENTS.md`) is proposed in the report; the orchestrating session applies it.

| step | command |
|---|---|
| status | `dig-a harness status SLUG` |
| run a unit (or the wave) | `dig-a harness run SLUG [UNIT]` / `--wave` (above); inside a run, the agent was handed its unit and brief |
| take a unit (maintainer, by hand) | `dig-a harness next SLUG --by NAME --as-maintainer "why"` prints the brief |
| finish it | `dig-a harness done SLUG UNIT --report FILE --by NAME` |
| between waves | `dig-a quality SLUG`, read the `harness:` lines, change what they show, try one improvement, `dig-a harness improve SLUG --what … --result …` (run it once, in the background; it records the step first, then rechecks; if it is cut off, `dig-a harness recheck SLUG`) |

## The project step: dig-a itself improves

- Start from [requests.md](requests.md): the maintainer's standing requests. Open and partial ones come before complaints; update their status when a step changes them.
- Every report's `harness:` line says what in the brief, the checks or dig-a got in the way.
- A book's improvement step changes that book (brief, hints, check scripts). It also rechecks every accepted unit, and runs one measured reading trial (below, "Book step: one reading trial").
- After 6 book steps (all books together) a project step is due: `harness next` refuses in every book until it is done.
- `dig-a project status` says whether one is due.
- **The project step works from the ranked list** of `dig-a project feedback`, with no candidate list from the coordinator. The list ranks:
  - open and partial requests in requests.md;
  - complaints, by reports, books and age (similar ones across books merged; diga-scoped and reviewer-found ones higher);
  - reviewer comment causes;
  - progress numbers that got worse or stayed flat over each book's last three waves (`dig-a progress`).
  Items the coordinator adds (`dig-a project feedback --add "…"`) appear in the same list, marked "from the coordinator". The harness lines since the last step follow the list.
- **A project step states which progress numbers it expects to move:** `dig-a project improve … --expects "first_error_vlm:down, min_per_unit:down"` (refused without it; names in `dig-a progress`, docs/commands.md). project-log.jsonl keeps the expectation and the numbers of the 24 hours before the step. The next `project feedback` opens with each number before and since the step, and whether it moved as expected. A book step may say `--expects` too.
- The project step changes dig-a (src/, docs/, tests/) for what recurs across books, and `dig-a project improve --what … --result …` records it only if the tests pass; it rechecks every book.
- Who does it: an agent given the feedback, like a unit. Changes to dig-a need a test.
- Make every change before running `dig-a project improve`: it runs the tests and rechecks every book (minutes), and records dig-a as it is when it starts.
- `harness.toml` is read by every `harness` command; edit it by writing a temp file and renaming it over the original. A load that hits a TOML error retries for about 2 seconds before failing, so a half-written file does not crash someone else's `harness next`.

- Project step 9: `harness improve` is refused when no unit was done since the last step (two or three records minutes apart inflated the count toward the project step); logs that already hold such duplicates count them once in `project status`.

- Project step 12: the faithful layer ([faithful](faithful.md)): printed header, row roles, spans; `structure`, `role`, `span`, `header`; `import --lines` and `show --lines` carry them; `check` tries a span in each column; export writes `faithful` in `.folio.json` and marks the CSV derived (tidy).

- Project step 14: `harness improve` records the step before its long part, is locked (one at a time), and rechecks only units whose pages, book files or dig-a code changed since they passed; one pin count (hand boxes are traced); details in [commands](commands.md).

- Project step 13: `structure --propose` reads the printed head, roles from the arithmetic, spans across rules; spans down rows (braces); reviewer comments need a recorded cause and are counted (`harness status`, `project feedback`), open comments shown by `harness next`/`done`; recurring check complaints (docs/commands.md).

- Project step 15: `dig-a progress` (R42), the ranked `project feedback` and `--expects` (R42); `dig-a reading-trial` and a benchmark robust to one broken read (R43); a comment's reach (R44).

- Project step b04f (2026-11-19): `structure --propose` takes a donor head of the same printed table first (map item, else the table number in the page head) and warns on another table's (c027); keys set aside by a reading follow `--number-columns` and chained renames, and legacy readings find their columns by the ids their names gave (c050: IIA keys under no column 269 → 1); a plain `--seen` drops a marking (c053); the citation check no longer reads 'footnote rows moved out' as naming a footnote (c259); '1934-35)' is no key (c035); `name --help` says the 64-character limit (c055).

## Reason codes grow (R45)

- Doubts, held digits and misprints carry codes from `src/diga/reasons.toml` ([reasons](reasons.md)). When none fits, an agent writes `other` and says it in the text.
- `project feedback` ranks a recurring `other` (2+ doubts, or 2+ books). `dig-a reasons --other` lists them all.
- The project step turns a recurring `other` into a code:
  - add it to reasons.toml (label 1-2 words, icon, group, meaning);
  - add a rule in `reasons.RULES` if old texts say it;
  - run `dig-a reasons --backfill`;
  - recode the `other`s it covers with `dig-a reasons REF --issue iNNN --why NEW`.
- Keep the list short: a new code must cover a recurring case that no existing code covers.

## Progress: is dig-a improving by itself? (R42)

`dig-a progress [BOOK] [--since DATE] [--by day|wave] [--steps] [--json]` rebuilds from the logs, per book and per day or wave:

| number | from |
|---|---|
| units, min/u, $/u | `done` events; claimed to done; costs.jsonl (`dig-a cost units` refreshes it) |
| pics/u | R108: pictures the accepted run's agent opened, median (an image in a tool result of its transcript: the Read of a crop `dig-a view` wrote). A run records its `looks` (pictures, `dig-a view` and `dig-a crossread` commands) in run.json at its end; older runs are counted from their transcript once and kept in the book's cache. `harness runs` shows `pics N xr N` a run |
| 1st err vlm / all | `quality`'s numbers (rows paired by label, failed tries out, only tables somebody looked at), by the day of the first reading |
| chk% | unit-time corrections made while a check's doubt stood on the table |
| recheck, review | values changed after the unit was accepted: a check's doubt raised after acceptance, or a comment open on the page (or a doubt `found_by` a reviewer); other later changes are counted as `after_other` |
| doubts/u, held/u | open doubts and held digits at the bin's end, per done unit |
| pin, struct | done units' tables pinned at their current version; with a recorded printed header |
| bench | the benchmark score standing at the bin's end |

- It writes library/progress.jsonl (all books, by day and by wave; derived, regenerable). `harness status` prints one trend line: the last wave against the one before.
- The viewer can read it through `progress.viewer_json(slug)`.

## A comment's reach (R44)

- Every cause of a comment has a reach: **cell**, **table**, **book** or **project** (every book).
  - `comments --answer --reach R` records it. When the cause is a complaint and no reach is given, it is taken as `cell` and the answer says so.
  - A complaint scoped to dig-a means project reach, so the reach is inferred from it.
  - `--cause-of cNNN --reach R` records it afterwards.
  - The reach is kept in the book's complaints.jsonl (`{"event": "reach"}`).
- **Project-reach causes rank near the top of `project feedback`.** Each one carries a count per book of the same gap: tables without a recorded header (`structure --backfill`), and pages not pinned or pinned by older code (`repin`, `pin.outdated`).
- **`harness next` in every book points at each project-reach cause** that is still open or about legacy work. The pointer gives the book's own count, and the book step backfills those cases.
- `dig-a progress` prints the legacy gaps per book as numbers to drive down. The table's `no-str` and `unpin` columns show them over time.

## Reviewers' comments: the worker runs them (R63)

A comments run, like a trial, is checked as fresh work: on a page accepted before structure was asked (R61), the run gives every element of that page an item before it is accepted. That is intended: a page a reviewer is looking at gets its structure then.

A reviewer's **send to agents** in the viewer reaches an agent without the coordinator.

- **A comments run** (`dig-a harness run SLUG --comments`, kind `comments`, Sonnet) is one agent on every comment queued for the book when it starts, grouped by page in its prompt. The prompt is dig-a's: each comment as `comments --queued` prints it, how to answer and judge reach, and the book's brief with its [done] list for those pages. It may change only the comments' pages.
  - It finishes with `dig-a harness done SLUG comments --report FILE`. Accepted (`comments_passed`) when every comment it was given is answered (closed, or answered and left open with the reason in the answer), a book-reach answer says on how many other pages it holds (`--elsewhere N`), and the pages pass the book's usual checks, as a trial does. No unit is marked done.
  - harness-log records `comments_run` (run, comment ids, pages) at the start, then `comments_passed` or `comments_rejected`.
  - One run per book at a time: a comments run does not start while any run of the book is going (exit 5), and unit, trial and wave runs wait while a comments run goes.
  - A run that fails or is not accepted marks the comments it left unanswered **needs the coordinator** (`needs_coordinator` in comments.jsonl, with the run and why). They are never retried by themselves. A book with no harness is marked the same way.
- **The worker**: `dig-a comments --work [--every S] [--once]` (foreground; the coordinator's tool, not gated), or `dig-a viewer --agents` (the same loop in a thread; off by default). Every few seconds (`[comments] every_seconds`, 5), for each book with queued comments and no run going, it starts `dig-a harness run SLUG --comments` in its own process (it outlives a viewer restart; its output goes to `runs/SLUG/.comments-worker.log`). Comments sent while a run is going wait for that book's next run. Different books run at the same time. No rate or spend limit.
  - It writes a heartbeat, `runs/.comments-worker.json`, which the viewer reads to say whether a worker is running.
  - R37: a send pulled from the online viewer (`reviewer NAME`) starts a run only when NAME is in `[comments] online_auto` (harness-run.toml, overridden in library/harness-run.toml). Other reviewers' sends wait for the maintainer's OK: `dig-a comments SLUG --send cNNN`, or sending it again from the local viewer.
- **What a comment shows** (`/api/comments` gives `state` and `worker`; the viewer asks again every 5 s while a comment of the page waits or is being worked on). States are built from comments.jsonl, run.json, the complaints ledger, harness-log and project-log; nothing new is stored but `needs_coordinator`, the reach's `elsewhere` count and the run id on complaint events:
  - saved, not sent;
  - waiting for an agent ("no agent worker is running" when none is), or waiting for the maintainer's OK;
  - being worked on (run id, since when);
  - answered (the answer, by whom), with what it set off beyond the page;
  - needs the coordinator (why, which run).
- **Reach decides what is automatic.**
  - Cell and table: done in the comments run.
  - Book: the run fixes the comment's own page and counts the others (`--reach book --elsewhere N`). It never starts the book's step or a refresh. The comment shows "the same holds on N other pages of this book: waiting for the book's next improvement step". `harness status`, `harness next` and the step's brief list it (`BOOK REACH: …`) until its complaint is closed.
  - Project: the complaint is scoped to dig-a. The worker starts no project step. The comment shows "points at dig-a itself: waiting for a project step". `project feedback` ranks it ("comment with project reach").
  - When the step that takes the complaint closes it (`complaints --fixed`, which now records the run), the comment says which step and what changed, from the fix's `--how`.
- **The coordinator** starts the book and project steps comments point at, and handles comments that need the coordinator: `dig-a comments --queued` lists them with the run and why; look at the run (`harness runs SLUG`), then send it again (`comments SLUG --send cNNN`) or answer it.

## Refreshing accepted units (R51)

Hand-in asks of new work what the refresh list lists for old work: the faithful record (a printed header on every table, a role on every line with no figure: `harness.faithful_bound`, R68), the structure (R61), placement (R65). A requirement added at hand-in comes with how accepted units catch up: `harness.CATCH_UP` names, for every `[done]` requirement `verify` reads, the refresh kinds that list the units lacking it, or why none is needed. `tests/test_requirements_refresh.py` fails for a requirement with no entry; the judge asks the same of any change (R64).

An accepted unit was read under the system of its day. A refresh brings it up to today's, keeping the work done.

- `dig-a harness refresh-list SLUG [UNIT] [--limit N] [--json] [--all]`: per accepted unit, what today's system expects and it lacks; `refresh-list all` gives one line per book. Oldest first, then most items. Kinds:
  - `structure`: a table with no printed header (R1); since checklist 17 also a line of column heads printed in the body and left as data with no role (`period-line`, answerable: a block's periods, or the header's own heads; `items.period_head_rows`): the header's lowest level when it is the first line of the body, else role `head` ([faithful](faithful.md)). On 2026-11-19: iia-1938-39 83 tables (76 first lines, 25 inside), no other book;
  - `roles`: a line holding only its first cell (a year, a heading) with no row role (c006);
  - `pins`: a page with a table, head or note never pinned, pinned by older code (`pin.PIN_CODE`) or changed since (mechanical: `dig-a pin SLUG/pN` pins every element of the page, heads and footnotes typed as key | text line by line (c113); or `dig-a repin SLUG --run`);
  - `names`: an element with no name (R46);
  - `items`: an element with content that is part of no item, the page's structure (R61, checklist 5; not mechanical: the agent decides the items, `dig-a map-add`, `dig-a part`);
  - `reasons`: a doubt, held digit or misprint with no reason code (R45);
  - `ocr`: cells the OCR reads otherwise, never checked against the print (R41; OCR noise is not one, R49). Strict since checklist 2 (c111, c112; `refresh.ocr_worth`): skipped when the cell has an open doubt, an engine (word or close-up) reads the settled value, the engines disagree among themselves, no read has the figure's length (unless two agree on one digit more or less inside it), the read differs in 3+ digits (another figure's word), it equals the line above or below, the cell is in a sum that holds, or every differing digit is a confusion the book's checked cells show to be the OCR's habit (3x the reading's). Indisch: 2 704 cells on 304 tables → 418 on 124. In a book with part marks a read counts as the settled value when every digit of every part is read, one character where the mark stands (numfmt.reads_parts), on the word with its edge punctuation dropped and ':' taken for the thousands mark (Mappas '262.1168836' for 262.116$836, '18:3628054' for 18.362$054: 12 of the 208 cells of its settling leftovers). The viewer's list of what waits for a person (`viewer.attention`) applies the same rule but drops a figure only for the reasons that are evidence for the settled value (`refresh.OCR_EVIDENCE`: an engine reads it, the sums hold with it); such a figure is listed under `for_information` with the reason. Measured over every book on the corrections made where the OCR was right (581): the whole rule would have hidden 211 (36%), these two reasons 15 (2.6%, all a sum that held with the wrong figure) (run 20261118T081612-tool-8be3). Since checklist 14 the item lists exactly what the viewer leaves to a person (`refresh.ocr_cells`, from `viewer.element_attention`: kind figure, not informed), on every pinned element of the unit's pages, a contents table too: a figure is spared only for an `OCR_EVIDENCE` reason or an open doubt on it; the other reasons of `ocr_worth` are given beside the cell as a hint (no read of the same length, the engines disagree, a word of another figure, the line above or below, a known confusion), and "the OCR read only the raised key" where the OCR's word is the cell's footnote key alone (a 'k) ' prefix, or a key the reading set aside). FAO round 1 left 18 such cells in 13 units to a person; one was a real error (p100/t49 r005, ¹17.4 typed '1) 7.4', read '117.4'). `harness done` (hand-in, and `--refresh`) shows the same cells, without refusing; they stay on the refresh list until checked or fixed. Measured over every book (run 20261118T142338-tool-330a): the viewer leaves 1 976 such figures to a person; the item listed 47 of them before, all 1 976 now (equal element by element); units newly listed for `ocr`: FAO 14, IIA 12, Indisch 47, Mappas 9, Mulhall 26, French 92, Censo 1. A figure checked against the print with no doubt open is recorded with `dig-a confirm REF/ROW/COL --seen … --outcome 'as printed' --no-doubt` (a `checked` event; it holds while the cell holds the value checked; c010);
  - `sums`: a sum doubt dig-a never tried to explain, or whose explanation nobody looked at (R50). Since checklist 15 a doubt an agent or a book's script raised with `--why sum-off` is listed too, whatever found it: `dig-a explain-sums SLUG --write` (or `dig-a check REF`) tries it on the sum it is about, and records 'norel' when no sum on the page has the figure as its total; any decision then answers it (tabgencom c140 c146 c151 c153 c216 c221; Mappas: 41 such doubts were never tried and never listed);
  - `left` (checklist 15): an open doubt the agent's own decision settles, left on a person's list: its why says `misprint` or `rounding` and its value to use is what the cell prints (a slip read as printed: `dig-a confirm REF --issue iNNN --outcome "misprint kept"`, rounding `"not an error"`), or its decision says a sum closes with its value to use ('adds to', 'closes', 'column sum'; not 'does not add to') and it carries no `--settled-by` claim, on an open doubt or a held cell's suggestion (`dig-a decide REF/ROW/COL --use VALUE --settled-by sum:…`, which dig-a checks; R82, R89). Each entry carries its own command. `harness done` (hand-in, and `--refresh`) prints the same lines and never refuses for them: the agent looks at the print again before settling (`refresh.left_items`);
  - `cites`: a settlement, decision or note whose words name a footnote, a quoted heading or another table and cite nothing (R52, [citations](citations.md));
  - `coverage`: a footnote that speaks of a territory, frontier or change of area and has no coverage note (R55, checklist 4; `dig-a coverage-note … --add`, [queries](queries.md));
  - `pictures`: a ▣ in a text with no picture record, a record whose place in the text is gone, a picture box that cuts its ink or takes in a neighbour's (R62, checklist 5; `refresh.picture_items`). Pictures still written as look-alike characters cannot be found from the record: a lesson;
  - `placement`: what hand-in refuses today (placement is asked of every unit handed in, in every book; `[done] placed` is no longer a setting) on units accepted before it did: cells with neither box nor reason, boxes off the page, far too small or too large for their text, or outside the row or column of their table (`pin.off_grid`: the same words matched elsewhere), boxes nobody looked at (R65, checklist 5; `refresh.placement_items`; `dig-a pin SLUG/pN --faults` lists them, read-only);
  - `refs`: a printed reference with no target: a footnote mark that leads to no footnote on its page, the next or the one before and has no recorded place, a reference in the text or one recorded by hand that leads nowhere (R69, checklist 7; `dig-a refs SLUG/pN --open`; not mechanical: the agent finds the notes, extracts them or says there are none). Since checklist 16 also a cell that holds its footnote key twice, set aside and again at the end of its text ('269[4) *]' with the key '4) *'; `printrefs.key_in_text`, the same at hand-in): fao-crops-1952 11 cells, iia-1938-39 9 (run 20261119T034443-tool-76af);
  - `waits` (R110, checklist 20): an open doubt whose place elsewhere in the book (`--waits-on`) is read since it was left waiting and that nobody decided again since: look there, settle with it or cite it; and an open doubt whose words say print elsewhere would settle it and record no place (with the map's first entries for its row; answerable with `dig-a looked`): find it, read it, or record it. `harness done` lists the same, never refusing ([review](review.md));
  - `comments`: a comment open on the unit's pages;
  - `lesson`: a comment made after acceptance that dig-a cannot decide for this unit ("check whether this applies", with its words).
- Each item says where, why it matters and the command that fixes it.
- An item's line names at most a few of its cells, then `… and K more (every one: dig-a harness refresh-list SLUG UNIT --all)`; nothing is dropped. `refresh-list SLUG UNIT --all` prints every one under its item, the refresh brief always does (`every one (N): …`), and hand-in prints every OCR cell (c137, c228, c230, c231, c233).
- **Lessons** are the comments of every book made after the unit was accepted (or last refreshed), within their reach (project: every book; book or none recorded: their book; table or cell: the unit with that page).
  - A comment's words (else its cause's) are matched to the kinds above (`refresh.LESSON_RX`). It applies when the unit has a gap of that kind, and is named on that item; otherwise it is recorded as not applying.
  - A comment that matches no kind becomes a `lesson` item; a question answered "no error" is not a lesson.
  - Folio-scoped complaints fixed since acceptance only annotate items ("tool fixes since"): redoing the item takes the fix.
- Staleness: the project step the unit was accepted at (or refreshed at) against now; a unit is **up to date** when its list is empty.
- `dig-a harness refresh SLUG UNIT --by NAME` claims the refresh (`refresh_claimed`) and prints the refresh brief: the list and the minimum rules (keep the work, corrections with `--seen`, pins first, answer only open comments). `harness brief SLUG UNIT --refresh` prints it without claiming; `harness release SLUG UNIT --refresh` gives it back.
- `dig-a harness done SLUG UNIT --refresh --report FILE --by NAME`:
  - refuses a new reading adopted over the accepted table, a correction without `--seen`, or a retired element;
  - reruns the unit's checks (`verify`, names required; the structure only for a unit accepted under it: the refresh list carries the rest as `items`);
  - holds what the refresh made to today's hand-in (R78): every element made since the claim (the page's text from a blocks reading, a
    table a reading made) is part of an item, placed and its boxes looked at (`harness.new_work_problems`). Before this, 6 of 40 trial
    refreshes were accepted with the text they made in no item and unreviewed;
  - accepts with other list items still open, by design: an old unit is not failed for requirements of a later day; they are recorded
    (`left`) and stay on `refresh-list`;
  - records `refreshed` with the system, the items before and after, the corrections, and what is left.
- A refresh is not a new unit: it does not count toward a wave.

### Every change reaches the accepted units (part C of R52)

- `dig-a project improve` must say how accepted units catch up: `--refresh-item KIND[,KIND]` (an item of `refresh.KINDS` that covers the change) or `--no-refresh-because "…"` (e.g. viewer only). Refused otherwise, like failing tests.
- A project step naming an item must raise `refresh.CHECKLIST` since the last step and set `refresh.ITEM_SINCE[KIND]`: units refreshed under an older checklist are listed again.
- `harness improve` (a book step) asks the same when its brief or checks (harness.toml) changed.
- Both record `refresh_items`, `checklist`, `no_refresh_because` with the step.
- `harness refresh-list` shows per unit `behind:` the steps (and checklist changes) it has not caught up with, by item kind, and which of those kinds it still has open.
- R52 is the first: `cites` (new), `ocr` and `pins` (rules changed), checklist 1 → 2.
- Counted:
  - `harness status` and `dig-a progress` give units up to date against stale, and refreshes with their median minutes and $ against a first read;
  - corrections made during a refresh are counted as `after_refresh` in `progress`;
  - `dig-a cost units` writes refresh windows as their own costs.jsonl rows (`kind: refresh`, status `refreshed`).
- Pilot first (R51): a few units, then compare their cost, minutes and items fixed with a first read before running widely.

## Book step: one reading trial (R43)

- Every book step runs one `dig-a reading-trial BOOK --change "…"` with one change: `--hint FILE`, `--prompt-note "…"`, `--box pad:N|page`, or `--model NAME`. `--ideas` lists a short menu; your own idea is welcome.
- The trial re-reads the benchmark tables twice with the change, and twice with the current method. It keeps the change only if it beats the current method by more than the book's benchmark noise (`dig-a benchmark SLUG --history` prints the noise).
- It records the trial in benchmark.jsonl (`trial: true`, never the book's score) and in method/experiments.toml.
- A kept change becomes the method: the hint file in `[benchmark]`, the brief.
- `harness improve` refuses a step with no trial since the last step. The exception is `--no-reading-trial-because "…"`, e.g. "every table of this book is typed from crops", which must say so. A book without `[benchmark]` may still give the free-text `--reading-trial`.

## Book step: record the printed structure

At every book improvement step, and in every brief:

- **New units** record the structure while typing: `^N` header lines, `# heading` / `#{item} heading`, `{total}`, and `{span=2,centre}` for a figure printed across columns. Use `dig-a structure REF --apply` if the table was not typed.
- **Done units** are backfilled over time, a few per step and not a mass migration: `dig-a structure REF --propose > s.txt`, check it against the page, edit it, then `dig-a structure REF --apply s.txt --seen …`.
- **Retire brief rules that resolve the print**, in favour of spans and roles. Examples: "centred goes to brut", `normalise-draft.py --centred-to-brut`, "label empty total rows 'Total'", a merged cell given to one column by convention. Write in the brief what replaces each rule.
- Count it in the step's `--result`: units with a recorded structure, rules retired.

## Complaints: filed until fixed

- Every report's `harness:` line is filed in the book's `complaints.jsonl`: `dig-a complaints SLUG --file UNIT --text "…"` (new) or `--file UNIT --same cNNN` (the same problem again); `--unfiled` lists what is not filed yet.
- A complaint stays open until `--fixed cNNN --how "what changed"` or `--rejected cNNN --how "why it is not a problem"`.
- A book's improvement step is refused while any report is unfiled, or while a complaint reported 3 or more times is open. One only dig-a can fix is marked `--scope cNNN dig-a`: `dig-a project feedback` lists it and the project step closes it.
- Why: before this a step saw only the complaints since the previous step, so an unfixed one was forgotten and came back as new (Indisch "tl_flags is useless" in 13 reports).

- A complaint whose fix is in dig-a but whose pages were done before it (legacy) is marked `--awaiting-refresh cNNN --how "…"`: still open, ranked lower, pointed at the refresh ("fix: refresh units …"), closed by `harness done --refresh` on its pages.

## Benchmark: is reading getting better?

- `[benchmark] elements = ["p47/t8a", "p110/imp|hint-country-pages.txt", …]` in a book's harness.toml: 3-4 settled tables of different layouts (optionally with the hint file the book now uses for them).
- `dig-a benchmark SLUG` re-reads them with the box of their first reading and the current hint, and scores the figures against the settled content; `--history` shows the trend. Every improvement step runs it and records the score beside its own.
- Why: the repair share of new units mixes easy and hard layouts and cannot show whether a change helped; the same pages re-read after each step can.
- Each table is read twice by default (`repeat = N` under [benchmark]), and every run is listed. With nothing changed, re-reads of the Indisch tables differed 1.5% vs 5.9%, so a change smaller than the runs' spread is not a measured gain.
- **One broken read does not make the score** (project step 15, scoring `robust-v1`). French p110/imp once read 195 wrong of 212 where the re-run read 2, and turned the book's 22 into 115 of 721.
  - A read is degenerate when it is empty, has its rows shifted (the figures are there but on other lines), or is far more wrong than the other read (`progress.bad_run`).
  - It is retried once and left out.
  - A table scores the better of two good reads, or the median of three.
  - `mean_wrong` keeps the old way of scoring beside it.
  - Older scores (a mean of the runs) are re-scored the same way for the noise and for `--history`.
- The noise of a book's benchmark is the 90th percentile of the change between consecutive robust scores.
- The benchmark has a wall-time limit (`max_minutes` under [benchmark], default 20; 0 = none) shared by all its reads and their retries. When the service is busy or keeps failing (429, 5xx, no answer after the retries) it stops, scores nothing, and `harness improve` records the step with `benchmark not run: service busy` (or `service failing`). Run `dig-a benchmark SLUG` again later; a partial score is never recorded.

- Project step 11: pin (`dig-a pin`), word boxes (`dig-a ocr`), layout regions (`dig-a layout`), `check:pin`, `check:unclaimed`, `coverage --figures`. `harness done` prints the unit's pin summary; a book requires pinning only with `pin = true` under `[done]` in its harness.toml.
- Missing boxes are the book agent's to chase (c006, c009): before `harness done`, pin the unit's tables again with the second look on (the default on fitted words; it also reads short figures close up, splits one OCR word over several cells, and asks the vision model for the leftovers), read the untraced figures `harness done` lists (`dig-a pin REF --list`), and box by hand (`dig-a pin REF/row/col --box …`) any figure still without a box on its print. A figure boxed on its ink but not read ("printed, not read") is accepted once you have looked at it.

## Judging changes (R58, R60)

- dig-a holds general tools; what a page needs, the unit's agent works out on that page; what holds across a book goes in the book (method/, hints, brief, check scripts, source.json options); dig-a changes only for a missing tool or a pattern shown across books.
- `dig-a judge [PATHS] --why "…" [--book SLUG] [--change FILE] [--dry-run]`: a judge run (Opus) reads the change (git diff of PATHS against HEAD, new files included, or a description), looks for the pattern and for counter-examples across the books, measures read-only, and gives a verdict: `keep-in-dig-a`, `keep-in-book`, `leave-to-units` or `reject`, with what to do instead. It changes nothing (the gate refuses; it may write only its run folder). The verdict is `verdict.json` in the run folder.
- `harness improve` and `project improve` keep a change only with `--judged RUN` (a judge run whose verdict is not reject) or `--not-judged-because "…"`.
- Unit runs are told: a page's rules are theirs, worked out and applied on that page; a rule for the book is proposed in the report, with the pages it was seen on and the pages checked where it would be wrong.
