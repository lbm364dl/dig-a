"""R127: a comment answered with reach "book" (or "project") queues the book's step (or a project step) by itself, and the comments worker
starts it when the book is free. The real case: tabgencom-fr-1928-p1 c018 (run 20261124T145006-comments-496b) answered a brace comment
with reach book, "not fixed, for the book's step", and no step followed. No real agent is launched: launchers are injected."""
import json

from diga import cli, commentwork as W, harness as H, lib, reachsteps as RS, runner, viewer
from test_comments_worker import Handle, finish, send, state_of
from test_runner import as_agent, book, ready, result_line  # noqa: F401  (book is a fixture)

quiet = lambda *a: None       # noqa: E731

C018 = ("From the reviewer (Justin): a brace '{' in a label means the label applies to every line it encloses. Here 'Indes { anglaises / "
        "hollandaises' keeps 'Indes' on the first line only; the second should read as Indes hollandaises the same way. Find every brace "
        "of this kind in the book and fix it at that reach.")
REPORT = ("# Run comments-496b, c018 (pdf 166 right)\nLooked at the page and its rows: no change made, no error on the page.\n"
          "Reach: book. Text search (find \"{\" and \"hollandaises\") shows braces on p189, 191, 192, 200, 253, 281 (labels keep the brace "
          "text, with a literal \"{\"); only p200 left has two rows whose label is bare \"hollandaises\" (r012, r044). Elsewhere = 1; not "
          "fixed, for the book's step.\nharness: nothing")


def answer_like_c018(cid):
    """The comments run as it went on c018: no error on the page, reach book, one other page, the rest left to the book's step."""
    def agent(cmd, prompt, env, folder, timeout):
        with as_agent(env):
            assert cli.main(["comments", "book", "--answer", cid, "--close", "--reach", "book", "--elsewhere", "1",
                             "--no-error", "p1 already reads Indes on both lines of the brace",
                             "--text", "This page already reads Indes on both lines; one other page lost it: left for the book's next step."]) == 0
        (folder / "report.md").write_text(REPORT)
        with as_agent(env):
            assert cli.main(["harness", "done", "book", "comments", "--report", str(folder / "report.md")]) == 0
        (folder / "transcript.jsonl").write_text(result_line() + "\n")
        return 0
    return agent


def a_step_before():
    """The book had its step already and no unit was done since: `harness improve` refuses a second step, but not one queued (R127)."""
    lib.append_jsonl(H.log_path("book"), lambda ex: {"event": "improved", "at": lib.now(), "by": "test", "what": "an earlier step"})


def step_agent(seen):
    def agent(cmd, prompt, env, folder, timeout):
        run = json.loads((folder / "run.json").read_text())
        seen.setdefault("prompts", []).append(prompt)
        seen.setdefault("runs", []).append(run)
        if run["kind"] == "step":
            with as_agent(env):
                seen.setdefault("improve", []).append(cli.main([
                    "harness", "improve", "book", "--what", "labels under a brace carry the label beside it", "--result", "p200 fixed",
                    "--harness-unchanged-because", "nothing said", "--no-reading-trial-because", "a step queued for comments that reach the book",
                    "--not-judged-because", "nothing in dig-a or the brief changed"]))
        (folder / "transcript.jsonl").write_text(result_line() + "\n")
        return 0
    return agent


def test_a_book_reach_answer_queues_the_books_step_and_the_worker_starts_it_once(book, capsys):
    ready()
    a_step_before()
    cid = send("book", 1, C018, ref="book/p1/t7")
    assert runner.run_comments("book", launcher=answer_like_c018(cid), say=quiet) == 0
    crun = next(r for r in runner.list_runs("book") if r["kind"] == "comments")
    q = RS.pending("book")
    assert [it["comment"] for it in q] == [cid] and q[0]["reach"] == "book" and q[0]["elsewhere"] == 1 and q[0]["from_run"] == crun["id"]
    st = state_of("book", cid)
    assert st["chain"]["waits_for"] == "book step" and "queued for the book's step: it starts by itself when the book is free" in st["text"]
    capsys.readouterr()
    assert cli.main(["harness", "status", "book"]) == 0
    assert f"STEP QUEUED: comment {cid} (reach book" in capsys.readouterr().out
    assert cli.main(["harness", "runs", "book"]) == 0
    assert f"queued, not started yet: the book's step for comment {cid}" in capsys.readouterr().out

    seen = {}
    w = W.Worker(starter=lambda s: pytest_fail("no comments are waiting"), every=0.01, say=quiet,
                 step_starter=lambda s: Handle(lambda: runner.run_one(s, step=True, launcher=step_agent(seen), say=quiet)))
    assert w.tick() == []                               # no comments run: the step is started instead
    assert "book" in w.steps
    w.steps["book"][0].t.join(10)
    assert w.steps["book"][0].rc == 0 and seen["improve"] == [0]       # a queued step is recorded though no unit was done since the last
    p = seen["prompts"][0]
    assert "QUEUED FOR THIS STEP (R127)" in p and "Indes { anglaises / hollandaises" in p      # the reviewer's words
    assert "This page already reads Indes on both lines" in p                                   # the answer
    assert "braces on p189, 191, 192, 200, 253, 281" in p and crun["id"] in p                   # what the comments run found
    assert seen["runs"][0]["queued"] == [cid]
    it = RS.item_of("book", cid)
    assert it["state"] == "done" and it["run"] == seen["runs"][0]["id"]
    # never twice: the worker starts nothing more, and answering it again (the step's agent may) queues nothing
    assert w.tick() == [] and w.tick_steps() == []
    assert RS.queue("book", cid, "book") is None
    assert "taken by the book's step" in state_of("book", cid)["text"]
    capsys.readouterr()
    assert cli.main(["harness", "runs", "book"]) == 0
    assert f"for {cid} (queued)" in capsys.readouterr().out


def pytest_fail(msg):
    raise AssertionError(msg)


def test_the_step_waits_for_a_free_book_and_can_be_turned_off(book, capsys):
    ready()
    cid = send("book", 1, C018, ref="book/p1/t7")
    assert runner.run_comments("book", launcher=answer_like_c018(cid), say=quiet) == 0
    started = []
    w = W.Worker(starter=lambda s: Handle(lambda: 0), every=0.01, say=quiet, step_starter=lambda s: started.append(s) or Handle(lambda: 0))
    with runner.unit_lock("book", "t7", "a-unit-run"):           # a unit run is going on the book: the step waits
        assert w.tick_steps() == [] and started == []
    later = send("book", 2, "and the other page?")
    assert w.tick_steps({"book": [later]}) == [] and started == []   # comments of the book wait first: they come before its step
    # turned off: nothing starts by itself; status says how to start it; a step started by hand takes it
    (lib.home() / "harness-run.toml").write_text('[comments]\nauto_steps = []\n')
    w2 = W.Worker(starter=lambda s: Handle(lambda: 0), every=0.01, say=quiet, step_starter=lambda s: started.append(s) or Handle(lambda: 0))
    assert w2.tick_steps({}) == [] and started == []
    capsys.readouterr()
    assert cli.main(["harness", "status", "book"]) == 0
    assert "starting by itself is off ([comments] auto_steps): start it with `dig-a harness run book --step`" in capsys.readouterr().out
    assert cli.main(["harness", "run", "book", "--step", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "QUEUED FOR THIS STEP (R127)" in out and "takes the step" not in out
    assert RS.pending("book")                                    # a dry run takes nothing
    (lib.home() / "harness-run.toml").write_text('[comments]\nauto_steps = ["book", "project"]\n')
    w3 = W.Worker(starter=lambda s: Handle(lambda: 0), every=0.01, say=quiet, step_starter=lambda s: started.append(s) or Handle(lambda: 0))
    assert w3.tick_steps({}) == ["book"] and started == ["book"]


def test_a_failed_step_needs_the_coordinator_and_is_queued_again_by_hand(book, capsys):
    ready()
    cid = send("book", 1, C018, ref="book/p1/t7")
    assert runner.run_comments("book", launcher=answer_like_c018(cid), say=quiet) == 0
    starts = []
    w = W.Worker(starter=lambda s: Handle(lambda: 0), every=0.01, say=quiet,
                 step_starter=lambda s: starts.append(s) or Handle(lambda: runner.run_one(s, step=True, launcher=lambda *a: 1, say=quiet)))
    assert w.tick_steps({}) == ["book"]
    w.steps["book"][0].t.join(10)
    it = RS.item_of("book", cid)
    assert it["state"] == "failed" and "exit 4" in it["why"]
    for _ in range(3):
        assert w.tick_steps({}) == []                         # not tried again by itself
    assert starts == ["book"]
    capsys.readouterr()
    assert cli.main(["harness", "status", "book"]) == 0
    out = capsys.readouterr().out
    assert f"STEP FAILED: comment {cid}" in out and f"dig-a comments book --queue-step {cid}" in out
    assert cli.main(["comments", "book", "--queue-step", cid]) == 0
    assert RS.item_of("book", cid)["state"] == "queued"
    # a step process that ends before any run took the items (refused to start): said on them, not retried
    w2 = W.Worker(starter=lambda s: Handle(lambda: 0), every=0.01, say=quiet, step_starter=lambda s: Handle(lambda: 1))
    assert w2.tick_steps({}) == ["book"]
    w2.steps["book"][0].t.join(10)
    assert w2.tick_steps({}) == []
    assert RS.item_of("book", cid)["state"] == "failed" and "before a run took them" in RS.item_of("book", cid)["why"]


def test_a_project_reach_queues_one_project_step_and_a_narrowed_reach_drops_it(book, tmp_path, monkeypatch):
    ready()
    from test_settling import _code_repo
    _code_repo(tmp_path, monkeypatch)          # R137: a project step works on a copy of dig-a's code: the test's own repository, not this one
    a = send("book", 1, "the boxes miss the units line", ref="book/p1/t7")
    b = send("book", 2, "a brace on this page too", ref="book/p2/t8")

    def agent(cmd, prompt, env, folder, timeout):
        with as_agent(env):
            assert cli.main(["complaints", "book", "--file", "comments", "--text", f"comment {a}: header boxes leave out the units line",
                             "--scope-new", "dig-a"]) == 0
            assert cli.main(["comments", "book", "--answer", a, "--close", "--text", "A tool matter."]) == 0       # project, inferred
            assert cli.main(["comments", "book", "--answer", b, "--close", "--reach", "book", "--elsewhere", "0",
                             "--no-error", "as printed", "--text", "Only here."]) == 0                            # nothing elsewhere
        return finish(folder, env) and 0
    assert runner.run_comments("book", launcher=agent, say=quiet) == 0
    assert [it["item"] for it in RS.pending(None)] == [f"book/{a}"] and RS.pending("book") == []
    seen = {}
    w = W.Worker(starter=lambda s: Handle(lambda: 0), every=0.01, say=quiet,
                 step_starter=lambda s: Handle(lambda: runner.run_project(launcher=step_agent(seen), say=quiet)))
    assert w.tick_steps({}) == [None]
    w.steps[None][0].t.join(10)
    assert "QUEUED FOR THIS STEP (R127)" in seen["prompts"][0] and "the boxes miss the units line" in seen["prompts"][0]
    assert seen["runs"][0]["kind"] == "project" and seen["runs"][0]["queued"] == [f"book/{a}"]
    assert RS.item_of("book", a)["run"] == seen["runs"][0]["id"]
    # a book reach narrowed to the table before its step started: dropped, never started
    assert cli.main(["comments", "book", "--cause-of", b, "--reach", "book", "--elsewhere", "3"]) == 0
    assert [it["comment"] for it in RS.pending("book")] == [b]
    assert cli.main(["comments", "book", "--cause-of", b, "--reach", "table"]) == 0
    assert RS.pending("book") == [] and RS.item_of("book", b)["state"] == "dropped"


def test_the_comments_brief_says_the_step_is_queued_by_the_answer(book):
    ready()
    send("book", 1, C018)
    out = []
    assert runner.run_comments("book", dry_run=True, say=out.append) == 0
    assert "the answer queues the book's step by itself (R127)" in "\n".join(map(str, out))
    assert viewer.queued("book")


def test_a_step_started_with_a_note_is_recorded_once_though_no_unit_was_done_since(book, tmp_path):
    """fao-crops-1953 c079 (R140): the coordinator started the book's step with a note (the purpose widened: plan the rest of the book);
    it planned 29 units and `harness improve` refused it, 'no unit has been done since'. A step started with a note rests on that note,
    once per run; a step with neither units, queued comments nor a note is still refused."""
    ready()
    a_step_before()
    note = tmp_path / "note.md"
    note.write_text("The purpose widened: every page of the book, not only its crop tables. Plan the rest.")
    seen = {}

    def twice(seen):
        inner = step_agent(seen)

        def agent(cmd, prompt, env, folder, timeout):
            rc = inner(cmd, prompt, env, folder, timeout)
            with as_agent(env):                 # the same run tries a second step: refused
                seen["improve"].append(cli.main(["harness", "improve", "book", "--what", "again", "--result", "again",
                                                 "--harness-unchanged-because", "x", "--no-reading-trial-because", "x",
                                                 "--not-judged-because", "x"]))
            return rc
        return agent
    assert runner.run_one("book", step=True, note=str(note), launcher=twice(seen), say=quiet) == 0
    assert seen["improve"] == [0, 1]
    steps = [e for e in H.events("book") if e["event"] == "improved"]
    assert len(steps) == 2 and steps[-1]["rests_on"] == f"the note run {seen['runs'][0]['id']} was started with"

    seen2 = {}                                  # no note, nothing queued, no unit since: refused as before
    runner.run_one("book", step=True, launcher=step_agent(seen2), say=quiet)
    assert seen2["improve"] == [1] and len([e for e in H.events("book") if e["event"] == "improved"]) == 2
