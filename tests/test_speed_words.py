"""Uniting a page's OCR words is looked up by text and digits, not by comparing every pair (the viewer's review of tabgencom spent
169 of 195 s in 118 million overlaps); the words it gives are those of the pairwise way, in the same order."""
import json
import random

from diga import lib, words


def _naive(got, engines):
    out = []
    for en in engines:
        fit = bool((got["engines"][en].get("fit") or {}).get("dpi"))
        for t in words._split([{"text": r[0], "box": r[1:5], "conf": r[5], "fit": fit} for r in got["engines"][en]["tokens"]]):
            dg = words._digits(t["text"])
            for u in out:
                if words._iou(t["box"], u["box"]) > 0.4 and (u["text"] == t["text"] or (dg and words._digits(u["text"]) == dg)):
                    u["engines"] = sorted(set(u["engines"]) | {en})
                    break
            else:
                out.append(dict(t, engines=[en]))
    return out


def _page(rng):
    texts = ["1", "12", "1 446", "—", ".", "»", "Total", "1.2", "1,2", "12a", "3", "a b c", "", "0"]
    def toks(n):
        out = []
        for _ in range(n):
            x, y = rng.uniform(0, 900), rng.uniform(0, 900)
            w, h = rng.choice([0, 3, 20, 60]), rng.choice([0, 8, 12])
            out.append([rng.choice(texts), x, y, x + w, y + h, rng.random()])
        return out
    base = toks(300)
    # the second engine sees many of the same words a little off, and words of its own
    again = [[t[0], t[1] + rng.uniform(-3, 3), t[2] + rng.uniform(-2, 2), t[3] + rng.uniform(-3, 3), t[4], t[5]] for t in base[:200]]
    return {"engines": {"paddle": {"tokens": base + again[:40], "fit": {"dpi": 300}}, "rapid": {"tokens": again + toks(100)}}}


def test_tokens_same_as_pairwise(monkeypatch):
    rng = random.Random(7)
    for _ in range(15):
        got = _page(rng)
        monkeypatch.setattr(words, "load_words", lambda slug, page, g=got: g)
        engines = [e for e in words.ENGINES if e in got["engines"]]
        assert len(engines) == 2
        new = words._tokens("x", 1)
        assert json.dumps(new) == json.dumps(_naive(json.loads(json.dumps(got)), engines))
        assert any(len(t["engines"]) == 2 for t in new)


def test_read_json_shared_follows_the_file(tmp_path):
    p = tmp_path / "a.json"
    lib.write_json(p, {"a": 1})
    assert lib.read_json_shared(p) == {"a": 1}
    assert lib.read_json_shared(p) is lib.read_json_shared(p)          # kept while unchanged
    lib.write_json(p, {"a": 2, "b": 3})
    assert lib.read_json_shared(p) == {"a": 2, "b": 3}                  # read again once it changes
    assert lib.read_json_shared(tmp_path / "none.json", {}) == {}
