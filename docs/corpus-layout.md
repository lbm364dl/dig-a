# Where things live: the tool, the harnesses, the corpus (design, 2026-11-15; not built yet)

The maintainer's aims: dig-a shipped as a general tool for people outside the team; the team's books worked by several people at
once (extracting, refreshing, fixing while others use the data); reviewers who only use the review site; nothing heavy in GitHub
(page records will grow); the team's Nextcloud (saco) as the shared store, reached by some as a synced folder and by others remotely.

| What | Where | Who |
|---|---|---|
| dig-a, the tool: code, docs, tests | GitHub, public repo | anyone |
| The books' harnesses: harness.toml, method/, hints, check scripts, map, the unit log (claimed, done), complaints | GitHub, a second repo (private, or public as examples; `dig-a lessons` reads it) | the team; other projects' agents if published |
| The books' data: original PDFs (`blobs/`), page records (events, readings, pins), page images | Nextcloud | the team |
| The review site | reads and writes the Nextcloud folder (comments, reviewers' writes, images) | reviewers, behind the login |

## Rules
- **The corpus location is a folder or a remote**, as `dig-a blobs` already takes (`/path`, `nc-csic:agents/dig-a-online`): the same code for a
  synced folder and for remote access.
- **Nothing in the shared folder is edited in place.** A run writes its results as new small files (named by time, author and run); no
  shared file is appended to or overwritten. A synced folder then never makes conflict copies and a remote upload never replaces
  anything. Each machine builds its working record of an element from those files, in order. The site already does this for
  reviewers' writes (`<slug>/reviews/*.json`).
- **Claims go through the harness repo**: before a run, pull, record the claim in the book's log, push; a rejected push means someone
  else claimed it. By unit, so different units of a book run in parallel; a book's improvement step claims the book. Stale claims are
  taken over on purpose (`--take-over`), saying whose.
- **A fix never overwrites**: it is a new event with a new version; exports carry `_ref`, and `dig-a stale` tells a data user what
  changed since their export.

## Work, in order
1. Move the books out of the tool repo (library/sources → the harness repo for the light files, Nextcloud for the page records);
   keep two or three small books' harnesses in the tool repo as examples and test fixtures.
2. Sync page records with the corpus location per unit: fetch a unit's pages when a run starts, write its results as new files at
   hand-in; rebuild the local record from the files.
3. Claims through the harness repo (pull, claim, push) in the runner.
4. The site's store back on Nextcloud (the function already supports it), after copying what was written to R2 since 2026-11-14;
   R2 kept as a mirror for when Nextcloud is down.
