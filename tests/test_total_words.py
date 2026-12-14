"""The words that say a line or a column is a total are one list, held by diga.structure.says_total; a recorded role overrides it."""
import ast
import re
from pathlib import Path

import pytest

from diga import aligned, explain, structure
from diga.structure import says_total

CODE = Path(__file__).resolve().parents[1] / "src" / "diga"
VOCABULARY = {"total", "totals", "totales", "totalen", "totali", "totale", "totaal", "totaux", "tot", "somme", "summa", "soma", "suma",
              "insgesamt", "gesamt", "zusammen", "ensemble", "generale", "generales", "合计", "总计", "共计", "合計", "総計"}
OWNER = ("structure.py", "_TOTAL_WORDS", "_TOTAL_SIGNS")


def members(text: str) -> set[str]:
    if "|" not in text:
        return set()
    out = set()
    for part in text.split("|"):
        core = re.sub(r"^(?:\(\?:|\(|\^|\\[Wsb][*+]?|\s)+", "", part)
        core = re.sub(r"(?:\)|\\b|\?|\$|\\\.|\s)+$", "", core)
        if core.lower() in VOCABULARY:
            out.add(core.lower())
    return out


def copies(path: Path, src: str) -> list[str]:
    tree = ast.parse(src)
    allowed = set()
    if path.name == OWNER[0]:
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(getattr(t, "id", None) in OWNER[1:] for t in node.targets):
                allowed |= {id(n) for n in ast.walk(node)}
    return [f"{path.name}:{node.lineno}: {node.value[:60]!r}" for node in ast.walk(tree)
            if id(node) not in allowed and isinstance(node, ast.Constant) and isinstance(node.value, str) and len(members(node.value)) >= 3]


def test_the_words_for_total_are_written_once():
    found = [c for p in sorted(CODE.rglob("*.py")) for c in copies(p, p.read_text(encoding="utf-8"))]
    assert not found, ("a second list of the words that say total; call diga.structure.says_total(text, anywhere=…) instead:\n  "
                       + "\n  ".join(found))


@pytest.mark.parametrize("src", [
    'import re\nTOTAL_WORDS = re.compile(r"total|totaal|totaux|totale|somme|summa|ensemble|gesamt|suma", re.I)\n',
    'import re\nTOTAL_WORD = re.compile(r"^\\W*(tot(al(es|en|i)?|aal|aux|\\.)?|summa|somme|soma|insgesamt|zusammen|ensemble)(\\W|$)", re.I)\n',
    'import re\nX = re.compile(r"^\\s*(?:(?:grand\\s+total|total|totaal|totaux|totale|summa|ensemble)\\b|tot\\.)", re.I)\n',
    'import re\nX = re.compile(r"totales|suma|soma")\n',
])
def test_a_planted_list_is_found(src):
    assert copies(Path("aligned.py"), src)


def test_what_is_not_a_list_of_total_words():
    assert not copies(Path("reasons.py"), 'X = r"(lines|rows) (add|sum)[^;]*(printed|totaux|total)"\n')
    assert not copies(Path("waits.py"), 'X = "les des une aux total totaux tableau"\n')
    assert not copies(CODE / "structure.py", (CODE / "structure.py").read_text(encoding="utf-8"))


@pytest.mark.parametrize("text", [
    "TOTALES",                    # anuario-es-1923 p4 g3 r014
    "Totales y promedios.",       # anuario-es-1943 p125 g3 r015
    "Totals §)",                  # iia-1938-39 p305 crops r021
    "» : total crop a)",          # iia-1938-39 p355 crops r011
    "» ensemble t)",              # iia-1938-39 p350 crops r016
    "*Total",                     # mulhall-dictionary-1899 p26 t07 r035
    "tot",                        # indisch-verslag-1940 p81 t23 r005: the column of sexes, m / v f / tot
    "Tot. res. Buitenzorg",       # indisch-verslag-1940 p55 t8d r032
    "Suma y sigue",               # anuario-es-1943 p281 g6 r017
    "TOTAL", "Totaal", "Totaux", "Grand total", "Insgesamt", "合计",
])
def test_a_line_whose_label_begins_with_a_total_word(text):
    assert says_total(text)


@pytest.mark.parametrize("text, first, anywhere", [
    ("Sumatra", False, False),                         # indisch-verslag-1940 p43 t7a r004: 'suma' inside a name
    ("Oostkust van Sumatra", False, False),            # indisch-verslag-1940 p59 t8f r027
    ("SUMAC et fustet *", False, False),               # tdc-fr-1867-1876-p1 p374
    ("Crop summary", False, False),                    # fao-crops-1949 p2 contents r016: 'summa' inside a word
    ("Pour la presque totalité il s'agit de mandarines.", False, False),   # iia-1938-39 p362 footnotes r007
    ("Aantal beleende panden naar de leensommen", False, False),           # indisch-verslag-1940 p7 reg r024
    ("General", False, False),                         # mulhall-dictionary-1899 p750 t10: a general price, not a sum
    ("Gen. No.", False, False),                        # mulhall-dictionary-1899 p828 t03: a general index number
    ("textTOTALES{/text}", False, False),              # anuario-es-1932 p106 g3 r051: markup typed into the cell; the word is not said
    ("Inrichtingen tot verzorging van blinden", False, False),   # indisch-verslag-1940 p8 reg r008: Dutch 'tot', to
    ("West-Java Tot.", False, True),                   # indisch-verslag-1940 p138 t67 r003
    ("PRODUCCION - TOTAL - Qm.", False, True),         # anuario-es-1943 p140 g4 c03: a column whose head names a total in its middle
    ("tons_total", False, True),                       # mulhall-dictionary-1899 p648 t08: a column id
    ("tot_m", True, False),                            # indisch-verslag-1940 p51 t8c: a column id, 'tot' for totaal
    ("soma_valores", True, True),                      # mappas-brasil-1841-42 p66 mappa
    ("Suma", True, True),                              # censo-ejidal-mx-1935 p103 t01 c
    ("Totale afzet (2) Total decrease", True, True),   # indisch-verslag-1940 p301 t212
])
def test_real_labels(text, first, anywhere):
    assert says_total(text) is first
    assert says_total(text, anywhere=True) is anywhere


def test_a_recorded_role_overrides_the_words():
    st = {"columns": [{"id": "label"}, {"id": "v"}], "rows": {"r1": {"label": "Sumatra", "v": "5"}, "r2": {"label": "Totales", "v": "5"}},
          "roles": {"r2": {"role": "data"}}}
    rl = structure.roles(st)
    assert rl["r1"]["role"] == "data" and rl["r2"]["role"] == "data" and rl["r2"]["recorded"]
    assert structure.infer_role(st, "r2")[0] == "total"


def test_the_sites_ask_the_owner():
    st = {"columns": [{"id": "tot_m", "name": "M."}, {"id": "general_number", "name": "Gen. No."}], "rows": {}, "header": []}
    assert explain.total_column(st, "tot_m") and not explain.total_column(st, "general_number")
    sp = {"rows": {"r1": {"label": "Sumatra", "v": "9"}, "r2": {"label": "Totals §)", "v": "9"}}, "columns": [{"id": "v", "name": "PRODUCCION - TOTAL - Qm."}]}
    assert not aligned._believed({"axis": "rows", "total": "r1"}, sp)
    assert aligned._believed({"axis": "rows", "total": "r2"}, sp)
    assert aligned._believed({"axis": "columns", "total": "v"}, sp)


def test_a_recorded_subtotal_is_a_sum_the_print_says():
    # indisch-verslag-1940 p109 t49 r008: 'Sumatra', recorded subtotal of r004-r007; believed before only because 'suma' is in 'Sumatra'
    sp = {"rows": {"r008": {"label": "Sumatra", "v": "20"}}, "columns": [{"id": "v"}], "roles": {"r008": {"role": "subtotal"}}}
    assert aligned._believed({"axis": "rows", "total": "r008", "matches": 4}, sp)
    assert not aligned._believed({"axis": "rows", "total": "r008", "matches": 4}, {**sp, "roles": {}})
