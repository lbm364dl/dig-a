"""R63: a comment sent to agents reaches one without the coordinator. A comments run takes every comment queued for a book; the worker
starts one per book at a time; what is beyond the page waits, visibly, for a step. No real agent is launched: launchers are injected."""
import json
import threading

import pymupdf
import pytest

from diga import cli, commentwork as W, harness as H, lib, runner, viewer
from test_runner import as_agent, book, ready, result_line  # noqa: F401  (book is a fixture)

quiet = lambda *a: None       # noqa: E731


def send(slug, page, text, ref=None, by="maintainer", sent=True):
    d = {"page": page, "text": text, "by": by, "send": sent}
    if ref:
        d["ref"] = ref
    return viewer.add_comment(slug, d)["id"]


def other_book(tmp_path):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "Other book")
    pdf = tmp_path / "other.pdf"
    doc.save(pdf)
    assert cli.main(["add", str(pdf), "--slug", "other", "--from", "made for the test"]) == 0
    H.path("other").write_text(H.path("book").read_text(encoding="utf-8").replace('slug = "book"', 'slug = "other"'))


def finish(folder, env, slug="book"):
    (folder / "report.md").write_text("answered the comments\nharness: nothing", encoding="utf-8")
    with as_agent(env):
        rc = cli.main(["harness", "done", slug, "comments", "--report", str(folder / "report.md")])
    (folder / "transcript.jsonl").write_text(result_line() + "\n", encoding="utf-8")
    return rc


def answer(env, cid, *extra, slug="book", text="Fixed: it reads 120 now."):
    with as_agent(env):
        return cli.main(["comments", slug, "--answer", cid, "--text", text, *extra])


def no_error(env, cid, slug="book"):
    return answer(env, cid, "--no-error", "the print reads so", "--close", slug=slug, text="The print reads so.")


def state_of(slug, cid):
    c = next(c for c in viewer.comments(slug) if c["id"] == cid)
    return W.with_states(slug, [c])[0]["state"]


# ---- the run kind ---------------------------------------------------------------------------------------------------------------

def test_the_prompt_holds_every_queued_comment_of_the_book_and_none_of_another(book, tmp_path):
    ready()
    other_book(tmp_path)
    a = send("book", 1, "maize in Bantam reads 12O", ref="book/p1/t7")
    b = send("book", 2, "Batavia row is shifted")
    send("book", 1, "only a note to myself", sent=False)
    send("other", 1, "a comment of another book")
    out = []
    assert runner.run_comments("book", dry_run=True, say=out.append) == 0
    text = "\n".join(map(str, out))
    assert "maize in Bantam reads 12O" in text and "Batavia row is shifted" in text
    assert "== pdf 1: 1 comment" in text and "== pdf 2: 1 comment" in text           # grouped by page
    assert "only a note to myself" not in text and "a comment of another book" not in text
    assert "--model sonnet" in text and "dig-a harness done book comments" in text and "--elsewhere N" in text
    assert runner.settings_for("comments")["model"] == "sonnet"
    assert not any(e["event"] == "comments_run" for e in H.events("book"))            # a dry run records nothing


def test_accepted_only_when_every_comment_is_answered(book):
    ready()
    a, b = send("book", 1, "Bantam maize?", ref="book/p1/t7"), send("book", 2, "Batavia maize?", ref="book/p2/t8")
    seen = {}

    def agent(cmd, prompt, env, folder, timeout):
        assert no_error(env, a) == 0
        with as_agent(env):
            assert cli.main(["note", "book/p3/x", "--text", "not a comment's page"]) == 1    # only the comments' pages
        seen["rc"] = finish(folder, env)
        return 0
    assert runner.run_comments("book", launcher=agent, say=quiet) == 3
    assert seen["rc"] == 1
    rej = [e for e in H.events("book") if e["event"] == "comments_rejected"][-1]
    assert f"comment {b}" in rej["why"] and f"comment {a}" not in rej["why"]
    run_ev = [e for e in H.events("book") if e["event"] == "comments_run"][-1]
    assert run_ev["comments"] == [a, b] and run_ev["run"]
    # the one it left is the coordinator's now, and not queued again
    assert state_of("book", b)["kind"] == "coordinator" and run_ev["run"] in state_of("book", b)["run"]
    assert state_of("book", a)["kind"] == "answered"
    assert [c["id"] for c in viewer.queued("book")] == []
    # both answered: accepted
    c = send("book", 1, "and the total?", ref="book/p1/t7")
    d = send("book", 2, "and Batavia?", ref="book/p2/t8")

    def agent2(cmd, prompt, env, folder, timeout):
        assert no_error(env, c) == 0
        assert answer(env, d, "--no-error", "as printed", text="Left open: please look at the scan again, it reads 200.") == 0
        assert finish(folder, env) == 0
        return 0
    assert runner.run_comments("book", launcher=agent2, say=quiet) == 0
    ok = [e for e in H.events("book") if e["event"] == "comments_passed"][-1]
    assert ok["comments"] == [c, d]
    assert state_of("book", d)["kind"] == "answered" and not state_of("book", d)["closed"]      # answered, left open with a reason
    assert not any(e["event"] == "done" and e["unit"] != "plan" for e in H.events("book"))      # no unit marked done


def test_the_books_run_lock_is_respected(book, capsys):
    ready()
    send("book", 1, "look at Bantam")
    with runner.unit_lock("book", "t7", "a-unit-run"):            # a unit run is going on the book
        assert cli.main(["harness", "run", "book", "--comments"]) == 5
        assert W.Worker(starter=lambda s: pytest.fail("started"), say=quiet).tick() == []
    with runner.unit_lock("book", "comments", "a-comments-run"):  # and the other way round
        with pytest.raises(runner.Busy):
            runner.run_one("book", "t7", launcher=lambda *a: 0, say=quiet)
        assert cli.main(["harness", "run", "book", "--comments"]) == 5
    assert viewer.queued("book")                                  # still waiting: a locked book is no failure


# ---- the worker ---------------------------------------------------------------------------------------------------------------------

class Handle:
    def __init__(self, fn):
        self.rc = None
        self.t = threading.Thread(target=self._go, args=(fn,))
        self.t.start()

    def _go(self, fn):
        try:
            self.rc = fn()
        except lib.DigaError:          # as `dig-a harness run` exits 1 on a refusal
            self.rc = 1

    def poll(self):
        return None if self.t.is_alive() else self.rc


def test_the_worker_runs_one_per_book_and_the_next_run_takes_what_came_meanwhile(book, tmp_path):
    ready()
    other_book(tmp_path)
    first = send("book", 1, "Bantam?")
    send("other", 1, "other book's comment")
    go, inside, prompts = threading.Event(), threading.Event(), {}

    def agent(cmd, prompt, env, folder, timeout):
        slug = json.loads((folder / "run.json").read_text(encoding="utf-8"))["slug"]
        mine = json.loads((folder / "run.json").read_text(encoding="utf-8"))["comments"]
        prompts.setdefault(slug, []).append(prompt)
        if slug == "book" and len(prompts["book"]) == 1:        # the first run of the book is still going while more is sent
            inside.set()
            go.wait(10)
        for cid in mine:
            assert no_error(env, cid, slug=slug) == 0
        assert finish(folder, env, slug) == 0
        return 0
    started = []
    starter = lambda s: started.append(s) or Handle(lambda: runner.run_comments(s, launcher=agent, say=quiet))   # noqa: E731
    w = W.Worker(starter=starter, every=0.01, say=quiet)
    assert sorted(w.tick()) == ["book", "other"]                  # different books at the same time
    assert inside.wait(10)
    w.running["other"][0].t.join(10)                              # (the fake agents share this process's environment: one at a time)
    assert W.worker_status()["alive"]
    late = send("book", 2, "a comment sent while the run is going")
    assert w.tick() == []                                         # one run per book: it waits
    assert state_of("book", first)["kind"] == "working" and state_of("book", late)["kind"] == "waiting"
    go.set()
    w.running["book"][0].t.join(10)
    assert state_of("book", first)["kind"] == "answered"
    assert w.tick() == ["book"]                                   # the next run takes it
    w.running["book"][0].t.join(10)
    runs = [r for r in runner.list_runs("book") if r["kind"] == "comments"]
    assert sorted(r["comments"] for r in runs) == [[first], [late]] and all(r["exit"] == 0 for r in runs)   # (two runs in one second list in either order)
    assert "a comment sent while the run is going" not in prompts["book"][0] and "other book's comment" not in prompts["book"][0]
    assert "a comment sent while the run is going" in prompts["book"][1]


def test_a_failed_run_marks_needs_the_coordinator_and_is_not_retried(book):
    ready()
    cid = send("book", 1, "Bantam?")
    starts = []

    def starter(s):
        starts.append(s)
        return Handle(lambda: runner.run_comments(s, launcher=lambda *a: 1, say=quiet))    # the agent fails, no answer
    w = W.Worker(starter=starter, every=0.01, say=quiet)
    assert w.tick() == ["book"]
    w.running["book"][0].t.join(10)
    st = state_of("book", cid)
    assert st["kind"] == "coordinator" and st["run"] and "exit 4" in st["why"]
    for _ in range(3):
        assert w.tick() == []                                     # not tried again
    assert starts == ["book"]
    assert cli.main(["comments", "--queued"]) == 0
    # sent again (the coordinator looked at it): taken again
    assert cli.main(["comments", "book", "--send", cid]) == 0
    assert state_of("book", cid)["kind"] == "waiting"
    assert w.tick() == ["book"]
    w.running["book"][0].t.join(10)


def test_a_book_with_no_harness_is_said_once_not_retried(book):
    cid = send("book", 1, "Bantam?")               # the fixture's book has no harness.toml
    w = W.Worker(starter=lambda s: Handle(lambda: runner.run_comments(s, launcher=lambda *a: pytest.fail("launched"), say=quiet)),
                 every=0.01, say=quiet)
    w.tick()
    w.running["book"][0].t.join(10)
    assert state_of("book", cid)["kind"] == "coordinator" and "no harness" in state_of("book", cid)["why"]
    assert w.tick() == []


# ---- the state a comment reports ------------------------------------------------------------------------------------------------------

def test_the_state_a_comment_reports_at_each_stage(book, monkeypatch):
    ready()
    cid = send("book", 1, "Bantam?", sent=False)
    assert state_of("book", cid) == {"kind": "saved", "text": "saved, not sent to agents"}
    viewer.answer_comment("book", cid, None, "maintainer", "send")
    st = state_of("book", cid)
    assert st["kind"] == "waiting" and not st["worker"] and "no agent worker is running" in st["text"]
    W.beat(5, "test", {})
    st = state_of("book", cid)
    assert st["kind"] == "waiting" and st["worker"] and st["text"] == "waiting for an agent"
    W.stop_beat()
    assert not W.worker_status()["alive"]
    seen = {}

    def agent(cmd, prompt, env, folder, timeout):
        seen["working"] = state_of("book", cid)
        assert no_error(env, cid) == 0
        assert finish(folder, env) == 0
        return 0
    assert runner.run_comments("book", launcher=agent, say=quiet) == 0
    assert seen["working"]["kind"] == "working" and seen["working"]["run"] and "being worked on" in seen["working"]["text"]
    st = state_of("book", cid)
    assert st["kind"] == "answered" and st["by"].startswith("claude subagent (sonnet, book comments") and st["answer"] == "The print reads so."
    # an online reviewer's send waits for the maintainer's OK (R37) and starts nothing
    on = send("book", 1, "from outside", by="reviewer anna")
    assert state_of("book", on)["kind"] == "approval"
    assert W.Worker(starter=lambda s: pytest.fail("started"), say=quiet).tick() == []
    W.stop_beat()
    (lib.home() / "harness-run.toml").write_text('[comments]\nonline_auto = ["anna"]\n', encoding="utf-8")
    assert state_of("book", on)["kind"] == "waiting"
    # the API gives the states and whether a worker runs
    kind, body = viewer.route("/api/comments", {"slug": ["book"]})
    assert {c["id"]: c["state"]["kind"] for c in body["comments"]}[cid] == "answered" and body["worker"]["alive"] is False


def test_reach_book_and_project_queue_a_step_the_comments_run_does_not_start_itself(book, capsys):
    ready()
    a = send("book", 1, "Bantam maize is a misread 6", ref="book/p1/t7")
    b = send("book", 2, "the boxes miss the units line", ref="book/p2/t8")

    def agent(cmd, prompt, env, folder, timeout):
        with as_agent(env):
            assert cli.main(["complaints", "book", "--file", "comments", "--text", f"comment {a}: no check compares 6 and 8"]) == 0
            assert cli.main(["complaints", "book", "--file", "comments", "--text", f"comment {b}: header boxes leave out the units line",
                             "--scope-new", "dig-a"]) == 0
        assert answer(env, a, "--reach", "book", "--close") == 0          # no count of the other pages yet
        assert answer(env, b, "--close", text="The boxes are a tool matter; it waits for dig-a to change.") == 0
        assert finish(folder, env) == 1                                    # a book reach needs its count
        with as_agent(env):
            assert cli.main(["comments", "book", "--cause-of", a, "--reach", "book", "--elsewhere", "12"]) == 0
        assert finish(folder, env) == 0
        return 0
    assert runner.run_comments("book", launcher=agent, say=quiet) == 0
    sa, sb = state_of("book", a), state_of("book", b)
    assert sa["kind"] == "answered" and sa["chain"]["reach"] == "book" and sa["chain"]["elsewhere"] == 12
    assert sa["chain"]["waits_for"] == "book step" and sa["chain"]["complaints"][0]["id"] == "c001"
    assert "the same holds on 12 other pages of this book: queued for the book's step: it starts by itself" in sa["text"]
    assert sb["chain"]["reach"] == "project" and sb["chain"]["waits_for"] == "project step"
    assert "points at dig-a itself: queued for a project step" in sb["text"]
    # R127: both are queued (the worker starts them); the comments run itself started nothing: no step, no project step, no refresh
    from diga import reachsteps as RS
    assert [it["comment"] for it in RS.pending("book")] == [a] and [it["comment"] for it in RS.pending(None)] == [b]
    assert {r["kind"] for r in runner.list_runs("book")} | {r["kind"] for r in runner.list_runs("_project")} == {"comments"}
    assert not any(e["event"] in ("improved", "refreshed", "claimed") for e in H.events("book"))
    assert not any(e.get("event") == "project_improved" for e in H.project_events())
    # harness status and next list the book-reach one; project feedback counts the project one
    capsys.readouterr()
    assert cli.main(["harness", "status", "book"]) == 0
    out = capsys.readouterr().out
    assert f"BOOK REACH: comment {a} (p1): the same holds on 12 other pages" in out and "c001" in out
    assert f"comment {a}" in "\n".join(runner._book_reach_part("book"))
    assert [x["comment"] for x in H.project_reach_causes()] == [b]
    from diga import progress as P
    assert any(x["kind"].startswith("comment with project reach") and f"book {b}" in x["id"] for x in P.ranked())
    # the book's step takes the complaint: the chain says which step and what changed
    step = runner.new_run("step", "book", None)
    step.update(status="running", pid=__import__("os").getpid())
    runner.save_run(step)
    with as_agent({"DIGA_RUN": step["id"], "DIGA_BY": step["by"]}):
        assert cli.main(["complaints", "book", "--fixed", "c001", "--how", "a 6 read as 8 is now looked at close up on every page"]) == 0
    sa = state_of("book", a)
    assert sa["chain"]["waits_for"] is None and sa["chain"]["taken_by"][0]["kind"] == "step"
    assert "taken by the book's improvement step" in sa["text"] and "close up on every page" in sa["text"]
