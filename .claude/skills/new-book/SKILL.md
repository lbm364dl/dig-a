---
name: new-book
description: Start a new book in dig-a. Use whenever the maintainer wants to start, try, add, register, set up or begin extracting a book, scan, PDF or volume that dig-a has no harness for yet ("let's try book X", "start the Y book", "add this PDF"). The coordinator registers it and starts the plan run (dig-a launches one Opus agent for the survey); it never surveys or reads the book itself.
---

# Starting a new book (coordinator)

The first run of a book (inspect it, understand its structure, set up its harness) is the `plan` unit. dig-a runs it: `dig-a harness run` launches one agent on **Opus** with dig-a's own plan brief (requests R24, R57). The coordinator does not import pages, read pages with a model, or decide units or method; without a run, dig-a refuses those commands on the book anyway.

## Steps

1. **Find the file and where it came from.** Check its hash against anything already registered (`dig-a sources`). Never publish or upload it anywhere.
2. **Register:** `.venv/bin/dig-a add PDF --slug SLUG --from "where it came from" [--link]`. Use `--link` for a big file kept elsewhere.
3. **Purpose:** ask the maintainer what the data is for, in one line, unless they already said it.
4. **Gather, don't read:** list what already exists for this book on the machine. That means other pipelines' OCR or text editions, indexes, earlier trials and keys for readers (`dig-a readers`). Only list them: look at them just enough to name them and their format.
5. **Write the note** (a file, e.g. in your scratchpad), facts only, no instructions that override the brief:

   ```
   The book: WHAT IT IS (title, edition, pages, language, layout seen at a glance, volumes).
   [book] purpose: THE MAINTAINER'S PURPOSE.
   Already available, as readings to MEASURE against the scan, never as truth: WHAT EXISTS AND WHERE.
   Readers with a key here: OUTPUT OF `dig-a readers`.
   Questions the plan must answer with evidence: WHAT IS SPECIAL ABOUT THIS BOOK.
   ```

6. **Start the plan run**, in the background: `.venv/bin/dig-a harness run SLUG --note NOTE`. It writes the draft harness, claims `plan`, and launches the agent on Opus. Check it first with `--dry-run` if in doubt (prints the command and the whole prompt, launches nothing).
7. **When it exits:** relay the run's `why`, cost and `report.md` (its folder is printed; `dig-a harness runs SLUG` lists runs). Exit 0: the plan was accepted (its checks are about substance: trial pages settled, every experiment measured, every page in a unit or left out, anchors in every volume, lessons named). Exit 3: not accepted; the last refusal says why; run it again with a note if the refusal needs context.
8. **Claims about dig-a** in the report ("dig-a cannot …") are unverified until someone checks the code (`dig-a complaints SLUG --claim cNNN --verified|--refuted`): relay them as claims, not facts. A change to dig-a they call for is the maintainer's decision; when asked, it goes to one Opus subagent from the coordinator's session, not to the runner.
9. Ask the maintainer before the first wave: `dig-a harness run SLUG --wave` (Sonnet, one agent per unit, in parallel).
