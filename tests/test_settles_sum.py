"""sum: with more than one unknown (R82): cells restored together, cells already restored, and the total's own sum doubt.

The rows are those of Mappas 1841-42: pdf 58 (Manteiga, the Transporte and two blotted cells, 3.731$60? and 10.133$3?5, under the
block total 126.988$984: only 600 with 365 closes) and pdf 29 (Calçado, 93.57?$865 and 3.08?$000: the two blots stand at the same
place value, so four pairs close and a person is asked)."""
import pytest

from diga import cli, lib, settles
from diga.element import Element
from tests.test_folio import library  # noqa: F401  (the fixture)

P58 = [("Transporte.", "23.733$000", ""), ("Rio Grande do Sul", "18.201$400", ""), ("Porto Alegre", "31.288$800", ""),
       ("Santos", "17.512$600", ""), ("Parahiba do Norte", "13.740$952", ""), ("Fortaleza", "1.541$400", ""),
       ("Aracaty", "800$000", ""), ("Santa Catharina", "3.731$60?", ""), ("Alagoas", "10.133$3?5", ""),
       ("Espirito Santo", "4.722$667", ""), ("Rio Grande do Norte", "1.583$200", ""), ("", "", "126.988$984")]       # r001..r012
P29 = [("Gram-Bretanha", "93.57?$865", ""), ("Belgica", "3.08?$000", ""), ("Cidades Hanseaticas", "136$600", ""),
       ("França", "675.837$795", ""), ("Hespanha", "1.298$000", ""), ("Portugal", "80.800$238", ""), ("Sardenha", "4.665$600", ""),
       ("Estados Unidos", "1.074$800", ""), ("Portos do Imperio", "824$468", ""), ("", "", "861.303$366")]           # r013..r022
CHAIN = [("a", "1?0", ""), ("b", "200", ""), ("", "", "320"),           # r023..r025: 320 = 1?0 + 200 leaves 120
         ("c", "5?", ""), ("", "", "178")]                              # r026, r027: 178 = 120 + 5? leaves 58, once r023 is restored
S58 = "sum:r012/valor_mercadoria=" + "+".join(f"r{n:03d}/valor_pais" for n in range(1, 12))
S29 = "sum:r022/valor_mercadoria=" + "+".join(f"r{n:03d}/valor_pais" for n in range(13, 22))


@pytest.fixture
def mappa(library, tmp_path):
    p = lib.source_dir("book") / "source.json"
    src = lib.read_json(p)
    src["numbers"] = {"thousands": ["."], "parts": [{"mark": "$", "radix": 1000}]}
    lib.write_json(p, src)
    csv = tmp_path / "mappa.csv"
    csv.write_text("pais,valor_pais,valor_mercadoria\n" + "".join(f"{a},{b},{c}\n" for a, b, c in P58 + P29 + CHAIN), encoding="utf-8")
    assert cli.main(["import", "book/p1/mappa", str(csv), "--method", "typed by hand"]) == 0
    return Element(lib.Ref.parse("book/p1/mappa"))


def held(el, row, col="valor_pais"):
    return el.issue(row, col, "a digit under a blot", "agent", why=["smudge"], evidence=["sum"])["id"]


def test_p58_two_blots_restored_together(mappa):
    st = mappa.state()
    ok = settles.check(mappa, st, "r008", "valor_pais", "3.731$600", S58, together={"r009/valor_pais": "10.133$365"})
    assert ok["together"] == {"book/p1/mappa/r009/valor_pais": "10.133$365"} and ok["assignments"] == 1
    assert "10.133$365" in settles.say(ok)
    with pytest.raises(lib.FolioError, match="two unknowns"):           # one unknown at a time: the other cell is held
        settles.check(mappa, st, "r008", "valor_pais", "3.731$600", S58)
    with pytest.raises(lib.FolioError, match="the one assignment that closes is"):
        settles.check(mappa, st, "r008", "valor_pais", "3.731$609", S58, together={"r009/valor_pais": "10.133$305"})
    with pytest.raises(lib.FolioError, match="does not fit"):
        settles.check(mappa, st, "r008", "valor_pais", "3.731$600", S58, together={"r009/valor_pais": "10.134$365"})
    with pytest.raises(lib.FolioError, match="not a cell of this sum"):
        settles.check(mappa, st, "r008", "valor_pais", "3.731$600", S58, together={"r014/valor_pais": "3.087$000"})


def test_p29_blots_at_the_same_place_value_are_refused_with_the_count(mappa):
    with pytest.raises(lib.FolioError, match="4 assignments"):
        settles.check(mappa, mappa.state(), "r013", "valor_pais", "93.578$865", S29, together={"r014/valor_pais": "3.087$000"})


def test_decide_with_restores_both_cells_and_each_claim_holds(mappa, capsys):
    i8, i9 = held(mappa, "r008"), held(mappa, "r009")
    base = ["decide", "book/p1/mappa/r008/valor_pais", "--issue", i8, "--decision", "x", "--use", "3.731$600"]
    assert cli.main(base + ["--with", "r009/valor_pais=10.133$365"]) != 0                         # --with needs a sum: claim
    assert cli.main(base + ["--with", "r014/valor_pais=3.087$000", "--settled-by", S58]) != 0     # a cell that is in no claim given
    assert not mappa.state()["issues"][i8].get("use")
    assert cli.main(["decide", "book/p1/mappa/r008/valor_pais", "--issue", i8, "--decision", "the block sum closes only so",
                     "--use", "3.731$600", "--with", "r009/valor_pais=10.133$365", "--settled-by", S58]) == 0
    assert "restored together" in capsys.readouterr().out
    st = mappa.state()
    for i, r, use in ((i8, "r008", "3.731$600"), (i9, "r009", "10.133$365")):
        iss = st["issues"][i]
        assert iss["use"] == use and iss["settles"][0]["kind"] == "sum"
        assert all(settles.holds(mappa, st, r, "valor_pais", use, s) for s in iss["settles"])
        assert settles.restored(mappa, st, r, "valor_pais") == use
    assert st["issues"][i9]["settles"][0]["together"] == {"book/p1/mappa/r008/valor_pais": "3.731$600"}
    # refused: nothing written on either cell
    i13, i14 = held(mappa, "r013"), held(mappa, "r014")
    assert cli.main(["decide", "book/p1/mappa/r013/valor_pais", "--issue", i13, "--decision", "?", "--use", "93.578$865",
                     "--with", "r014/valor_pais=3.087$000", "--settled-by", S29]) != 0
    st = mappa.state()
    assert not st["issues"][i13].get("settles") and not st["issues"][i14].get("settles")
    # a printed cell of the sum changes: the restoration goes back to a person
    mappa.correct("r010", "valor_pais", "4.722$668", "agent", "test: a line of the sum changes", seen="as set")
    st = mappa.state()
    assert settles.restored(mappa, st, "r008", "valor_pais") is None


def test_a_chain_through_a_restored_cell_holds_only_while_its_claim_holds(mappa):
    ia, ic = held(mappa, "r023"), held(mappa, "r026")
    st = mappa.state()
    s2 = "sum:r027/valor_mercadoria=r023/valor_pais+r026/valor_pais"
    with pytest.raises(lib.FolioError, match="two unknowns"):           # r023 held, not yet restored
        settles.check(mappa, st, "r026", "valor_pais", "58", s2)
    first = settles.check(mappa, st, "r023", "valor_pais", "120", "sum:r025/valor_mercadoria=r023/valor_pais+r024/valor_pais")
    mappa.decide(ia, "the sum leaves one value", "agent", use="120", settles=[first])
    st = mappa.state()
    ok = settles.check(mappa, st, "r026", "valor_pais", "58", s2)
    assert ok["restored"] == {"book/p1/mappa/r023/valor_pais": "120"} and "as restored" in settles.say(ok)
    mappa.decide(ic, "the sum leaves one value", "agent", use="58", settles=[ok])
    assert settles.holds(mappa, mappa.state(), "r026", "valor_pais", "58", ok)
    mappa.correct("r024", "valor_pais", "210", "agent", "test: a line of the first sum changes", seen="as set")
    st = mappa.state()                                                  # r023's own claim no longer holds: neither does the chain
    assert settles.restored(mappa, st, "r023", "valor_pais") is None
    assert not settles.holds(mappa, st, "r026", "valor_pais", "58", ok)


def test_a_claim_resting_on_itself_does_not_count(mappa):
    """Two held cells each 'restored' by a claim that counts the other as restored: neither rests on print."""
    ia, ic = held(mappa, "r023"), held(mappa, "r026")
    s1 = "sum:r025/valor_mercadoria=r023/valor_pais+r024/valor_pais"
    s2 = "sum:r027/valor_mercadoria=r023/valor_pais+r026/valor_pais"
    st = mappa.state()
    mappa.decide(ia, "x", "agent", use="120", settles=[{"kind": "sum", "total": "book/p1/mappa/r027/valor_mercadoria",
                                                         "parts": ["book/p1/mappa/r023/valor_pais", "book/p1/mappa/r026/valor_pais"]}])
    mappa.decide(ic, "x", "agent", use="58", settles=[{"kind": "sum", "total": "book/p1/mappa/r027/valor_mercadoria",
                                                        "parts": ["book/p1/mappa/r023/valor_pais", "book/p1/mappa/r026/valor_pais"]}])
    st = mappa.state()
    assert settles.restored(mappa, st, "r023", "valor_pais") is None and settles.restored(mappa, st, "r026", "valor_pais") is None
    with pytest.raises(lib.FolioError):
        settles.check(mappa, st, "r026", "valor_pais", "58", s2)
    assert settles.check(mappa, st, "r023", "valor_pais", "120", s1)    # the first sum still settles it on its own


def test_the_totals_own_sum_doubt_does_not_block_the_claim(mappa):
    mappa.correct("r008", "valor_pais", "3.731$600", "agent", "test: one blot only", seen="as set")
    st = mappa.state()
    members = [f"r{n:03d}" for n in range(1, 12)]
    sd = mappa.issue("r012", "valor_mercadoria", "states 126.988$984, but the sum is 126.988$924", "dig-a check", found_by="check:sum",
                     detail={"members": members, "axis": "rows", "member_col": "valor_pais", "printed": 126988984, "sum": 126988924})
    st = mappa.state()
    ok = settles.check(mappa, st, "r009", "valor_pais", "10.133$365", S58)
    assert ok.get("total_doubted")
    other = "sum:r012/valor_mercadoria=" + "+".join(f"r{n:03d}/valor_pais" for n in range(2, 12))     # not this very sum
    with pytest.raises(lib.FolioError, match="not clear or doubted"):
        settles.check(mappa, st, "r009", "valor_pais", "10.133$365", other)
    mappa.issue("r012", "valor_mercadoria", "the 9 may be a 4", "agent", why=["look-alike"])     # another doubt on the total: blocks
    with pytest.raises(lib.FolioError, match="not clear or doubted"):
        settles.check(mappa, mappa.state(), "r009", "valor_pais", "10.133$365", S58)
    assert sd


def test_a_restored_cell_holds_its_value_for_sums_and_the_table(tmp_path, monkeypatch):
    """R92: once dig-a has checked the evidence the cell's value is the restored number; the text keeps what the print shows."""
    from diga import checks, cli, lib, viewer
    from diga.element import Element, with_restored
    monkeypatch.setenv("FOLIO_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("FOLIO_BY", "test")
    import pymupdf
    doc = pymupdf.open(); doc.new_page(); doc.save(tmp_path / "b.pdf")
    assert cli.main(["add", str(tmp_path / "b.pdf"), "--slug", "book", "--from", "test"]) == 0
    f = tmp_path / "t.csv"
    f.write_text("region,a,b,total\nBantam,1?0,30,150\nBatavia,200,40,240\nTotal,320,70,390\n", encoding="utf-8")
    assert cli.main(["import", "book/p1/t", str(f), "--method", "typed"]) == 0
    el = Element(lib.Ref.parse("book/p1/t"))
    el.issue("r001", "a", "a blot hides the middle digit", "test", found_by="reader")
    i = el.open_issues()[0]["id"]
    assert cli.main(["decide", "book/p1/t/r001/a", "--issue", i, "--decision", "the column total settles it", "--use", "120",
                     "--settled-by", "sum:r003/a=r001/a+r002/a", "--why", "smudge", "--evidence", "column-sum"]) == 0
    st = el.state()
    assert st["rows"]["r001"]["a"] == "1?0" and st["restored"][("r001", "a")]["use"] == "120"
    shown = with_restored(st)
    assert shown["rows"]["r001"]["a"] == "120" and shown["printed"][("r001", "a")] == "1?0" and with_restored(shown) is shown
    assert not any(r.get("unread") for r in checks.table_sums(st, as_printed=False))  # asked for, the row sum 120 + 30 = 150 is checked
    out = tmp_path / "t.out.csv"
    assert cli.main(["export", "book/p1/t", "--out", str(out)]) == 0
    assert ",120,30,150" in out.read_text(encoding="utf-8") and "1?0" not in out.read_text(encoding="utf-8")
    assert "restored from evidence dig-a checked (the print shows '1?0')" in (tmp_path / "t.out.csv.status.csv").read_text(encoding="utf-8")
    v = viewer.element_view("book/p1/t")
    assert v["rows"][0]["cells"]["a"] == "120" and v["restored"]["r001|a"]["printed"] == "1?0" and "r001|a" not in v["held"]
    assert "sum of 2 printed cells" in v["restored"]["r001|a"]["rests"][0]
