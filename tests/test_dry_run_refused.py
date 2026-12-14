"""--dry-run given where a command does not read it is refused and records nothing (fao-crops-1953 c041, c165: `part REF --none
--dry-run` took the part away; `cite REF --issue … --cites … --dry-run` wrote the citation). Where it is read, it still works."""
from diga import lib
from diga.element import Element
from test_diga import library, run  # noqa: F401  (the fixture)
from tests.test_runner import book  # noqa: F401  (a book of three pages: tables on pdf 1 and 2)


def _st():
    return Element(lib.Ref.parse("book/p1/t7")).state()


def test_dry_run_is_refused_where_the_call_records_at_once(library, capsys):
    assert run("flag", "book/p1/t7/r002/maize", "--reason", "a pencil mark over the figure", "--why", "other") == 0
    iid = next(iter(_st()["issues"]))
    name = _st().get("name")
    capsys.readouterr()
    calls = {
        "cite": ["cite", "book/p1/t7", "--issue", iid, "--cites", "r001", "--dry-run"],
        "reasons": ["reasons", "book/p1/t7", "--issue", iid, "--why", "smudge", "--evidence", "close-look", "--dry-run"],
        "name": ["name", "book/p1/t7", "--ours", "maize and rice by province", "--dry-run"],
        "part": ["part", "book/p1/t7", "--none", "--dry-run"],
    }
    for cmd, argv in calls.items():
        assert run(*argv) == 1, cmd
        err = capsys.readouterr().err
        assert f"dig-a {cmd}: --dry-run works only with" in err and "nothing was recorded" in err, err
    st = _st()
    i = st["issues"][iid]
    assert not i.get("cites") and i.get("why") == ["other"] and st.get("name") == name
    # the same calls without --dry-run record
    assert run(*calls["cite"][:-1]) == 0 and _st()["issues"][iid].get("cites")
    assert run(*calls["name"][:-1]) == 0 and _st().get("name") == "maize and rice by province"
    # where --dry-run is read it still is
    assert run("reasons", "book", "--backfill", "--dry-run") == 0


def test_a_dry_run_of_some_pages_looks_for_the_units_tables_over_all_its_pages(book, capsys):  # noqa: F811
    """fao-crops-1960 c038: `harness done SLUG UNIT --dry-run --pages 229` on the title page of a table unit refused 'no table element
    on these pages', though the unit's other pages hold its tables (the dry run of the whole unit accepted that)."""
    from diga import harness as H
    H.path("book").write_text('[book]\nslug = "book"\nwave = 9\n[plan]\nstatus = "ready"\n[method]\nsummary = "typed"\n'
                              '[[unit]]\nid = "plan"\npages = []\nkind = "plan"\n[[unit]]\nid = "u1"\ntitle = "t"\npages = [2, 3]\n',
                              encoding="utf-8")
    capsys.readouterr()
    run("harness", "done", "book", "u1", "--dry-run", "--pages", "3")
    out = capsys.readouterr().out
    assert "nothing recorded (--dry-run)" in out and "no table element" not in out
    H.path("book").write_text(H.path("book").read_text(encoding="utf-8").replace("pages = [2, 3]", "pages = [3]"), encoding="utf-8")
    run("harness", "done", "book", "u1", "--dry-run", "--pages", "3")
    assert "no table element on these pages" in capsys.readouterr().out          # a unit with no table anywhere still says so
