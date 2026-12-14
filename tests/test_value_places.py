"""pdf._value_places strips each piece's digits once and stops a run as soon as it cannot spell the value (slips.measure asked 862
values of one unit's pages: 7 of its 13 s); it finds the same places, in the same order, as walking every run of three."""
import random
import re

from diga import pdf


def _naive(words, value):
    d = lambda s: re.sub(r"\D", "", s)
    target = d(value)
    out = []
    if not target:
        return out
    by_line = {}
    for w in words:
        by_line.setdefault(w["line"], []).append(w)
    for ws in by_line.values():
        ws.sort(key=lambda w: w["box"][0])
        for i in range(len(ws)):
            for j in range(i, min(i + 3, len(ws))):
                run = ws[i:j + 1]
                if "".join(d(w["text"]) for w in run) == target and all(d(w["text"]) for w in run):
                    out.append({"box": [run[0]["box"][0], min(w["box"][1] for w in run), run[-1]["box"][2], max(w["box"][3] for w in run)],
                                "y": sum(w["y"] for w in run) / len(run)})
    return out


def test_same_places_as_every_run():
    rng = random.Random(3)
    pieces = ["1", "12", "123", "1 234", "—", ".", "a", "4", "34", "1.2", "12,3", "", "x9", "0"]
    for _ in range(200):
        words = []
        for k in range(rng.randint(0, 40)):
            x = rng.uniform(0, 900)
            words.append({"text": rng.choice(pieces), "line": rng.randint(0, 5), "box": [x, 10.0, x + 20, 20.0], "y": rng.uniform(0, 50)})
        for value in ["1234", "12", "1", "123", "4", "", "—", "12.3", "0", "3412"]:
            assert pdf._value_places([dict(w) for w in words], value) == _naive([dict(w) for w in words], value)
