from __future__ import annotations

import re
from dataclasses import dataclass, field

HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][\w-]*)\1")
ASSIGN = re.compile(r"^([A-Za-z_]\w*)(\[[^\]]*\])?\+?=(.*)$", re.S)
VAR = re.compile(r"\$\{([A-Za-z_]\w*)\}|\$([A-Za-z_]\w*|[@*1-9])")
KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "!", "time", "fi", "esac", "in", "select"}
WRAPPERS = {"nohup", "nice", "exec", "command", "builtin", "sudo", "time", "stdbuf", "env", "timeout", "xargs", "ionice", "setsid"}
WORD_END = set(" \t\n;&|()<>`")
VALUED = {("xargs", o) for o in ("-n", "-P", "-I", "-L", "-d", "-s")} | {("timeout", "-k"), ("timeout", "-s"), ("time", "-f"), ("time", "-o"),
                                                                            ("nice", "-n"), ("ionice", "-c"), ("ionice", "-n")}


@dataclass
class Simple:
    words: list
    piped: bool = False
    heredoc: bool = False
    funcdef: bool = False
    times: int = 1
    bare: list = field(default_factory=list)
    pattern: bool = False
    background: bool = False


def _drop_heredoc_bodies(text: str) -> str:
    lines, out = text.split("\n"), []
    i = 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        tags = [m.group(2) for m in HEREDOC.finditer(line) if line[max(m.start() - 1, 0):m.start()] != "<"]
        i += 1
        for tag in tags:
            while i < len(lines) and lines[i].strip() != tag:
                i += 1
            i += 1
    return "\n".join(out)


def _closing(s: str, i: int, open_: str, close: str) -> int:
    depth = 0
    while i < len(s):
        if s[i] == open_:
            depth += 1
        elif s[i] == close:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(s) - 1


class _Lexer:
    def __init__(self):
        self.out: list[Simple] = []
        self.stack: list = []
        self.words, self.bare, self.word, self.quoted = [], [], None, False
        self.piped, self.heredoc, self.dq, self.tick = False, False, False, False

    def put(self, s, quoted=False):
        self.word = (self.word or "") + s
        self.quoted = self.quoted or quoted

    def end_word(self):
        if self.word is not None:
            self.words.append(self.word)
            self.bare.append(not self.quoted)
        self.word, self.quoted = None, False

    def end(self, piped=False, pattern=False, background=False):
        self.end_word()
        if self.words:
            self.out.append(Simple(self.words, self.piped, self.heredoc, bare=self.bare, pattern=pattern, background=background))
        self.words, self.bare, self.piped, self.heredoc = [], [], piped, False

    def mark(self, w):
        self.end()
        self.out.append(Simple([w], bare=[True]))

    def push(self, tick=False):
        self.stack.append((self.words, self.bare, self.word, self.quoted, self.piped, self.heredoc, self.dq, self.tick))
        self.words, self.bare, self.word, self.quoted = [], [], None, False
        self.piped, self.heredoc, self.dq, self.tick = False, False, False, tick

    def pop(self):
        self.end()
        (self.words, self.bare, self.word, self.quoted, self.piped, self.heredoc, self.dq, self.tick) = self.stack.pop()
        self.put("$(...)", quoted=True)


def _target(s, i):
    while i < len(s) and s[i] in " \t":
        i += 1
    q = None
    while i < len(s):
        c = s[i]
        if q:
            q = None if c == q else q
        elif c in "'\"":
            q = c
        elif c in WORD_END:
            break
        i += 1
    return i


def _redirect(lx, s, i):
    if lx.word is not None and lx.word.isdigit():
        lx.word = None
    if s.startswith("<<<", i):
        return _target(s, i + 3)
    if s.startswith("<<", i):
        lx.heredoc = True
        m = HEREDOC.match(s, i)
        return m.end() if m else i + 2
    j = i
    while j < len(s) and s[j] in "<>&|":
        if s[j] == "&" and j > i and (j + 1 >= len(s) or s[j + 1].isdigit() or s[j + 1] == "-"):
            j += 1
            while j < len(s) and (s[j].isdigit() or s[j] == "-"):
                j += 1
            return j
        j += 1
    return _target(s, j)


def commands(text: str) -> list[Simple]:
    s = _drop_heredoc_bodies(text or "")
    lx = _Lexer()
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if s.startswith("$((", i) or s.startswith("${", i):
            j = _closing(s, i + 1, s[i + 1], ")" if s[i + 1] == "(" else "}")
            if s[i + 1] == "(" and s[j + 1:j + 2] == ")":
                j += 1
            lx.put(s[i:j + 1], quoted=lx.dq)
            i = j + 1
            continue
        if lx.dq:
            if c == '"':
                lx.dq = False
            elif c == "\\" and i + 1 < n:
                lx.put(s[i + 1])
                i += 1
            elif s.startswith("$(", i):
                lx.push()
                i += 2
                continue
            elif c == "`":
                lx.push(tick=True)
            else:
                lx.put(c)
            i += 1
            continue
        if c == "'":
            j = s.find("'", i + 1)
            j = n if j < 0 else j
            lx.put(s[i + 1:j], quoted=True)
            i = j + 1
        elif c == '"':
            lx.dq = True
            lx.put("", quoted=True)
            i += 1
        elif c == "\\":
            if s[i + 1:i + 2] != "\n":
                lx.put(s[i + 1:i + 2], quoted=True)
            i += 2
        elif c == "#" and lx.word is None:
            j = s.find("\n", i)
            i = n if j < 0 else j
        elif c == "(" and lx.word is not None and lx.word.endswith("=") and ASSIGN.match(lx.word):
            j = _closing(s, i, "(", ")")
            lx.put(s[i:j + 1], quoted=True)
            i = j + 1
        elif s.startswith("$(", i) or ((c in "<>") and s[i + 1:i + 2] == "("):
            lx.push()
            i += 2
        elif c == "`":
            if lx.tick:
                lx.pop()
            else:
                lx.push(tick=True)
            i += 1
        elif c == ")":
            if lx.stack and not lx.tick:
                lx.pop()
            else:
                lx.end(pattern=True)
            i += 1
        elif c == "(":
            lx.end_word()
            if re.match(r"\(\s*\)", s[i:]) and len(lx.words) == 1:
                lx.out.append(Simple(lx.words, lx.piped, funcdef=True, bare=lx.bare))
                lx.words, lx.bare, lx.piped = [], [], False
                i = s.index(")", i) + 1
            elif s.startswith("((", i):
                lx.end()
                j = _closing(s, i, "(", ")")
                i = j + 1
            else:
                lx.end()
                i += 1
        elif c in "<>" or (c == "&" and s[i + 1:i + 2] == ">"):
            i = _redirect(lx, s, i)
        elif c in " \t":
            lx.end_word()
            i += 1
        elif c in ";\n":
            lx.end()
            i += 1
        elif c == "&":
            lx.end(background=s[i + 1:i + 2] != "&")
            i += 2 if s[i + 1:i + 2] == "&" else 1
        elif c == "|":
            if s[i + 1:i + 2] == "|":
                lx.end()
                i += 2
            else:
                lx.end(piped=True)
                i += 2 if s[i + 1:i + 2] == "&" else 1
        elif c in "{}" and lx.word is None and (i + 1 >= n or s[i + 1] in WORD_END):
            lx.mark(c)
            i += 1
        else:
            lx.put(c)
            i += 1
    while lx.stack:
        lx.pop()
    lx.end()
    return lx.out


def _expand(word: str, env: dict) -> str:
    return VAR.sub(lambda m: env.get(m.group(1) or m.group(2), m.group(0)), word)


def _words(cmd: Simple, env: dict) -> list:
    out = []
    bare = cmd.bare or [True] * len(cmd.words)
    for w, b in zip(cmd.words, bare):
        if w == "$@" and "@" in env:
            out += env["@"].split("\x00") if env["@"] else []
            continue
        x = _expand(w, env)
        out += x.split() if b and VAR.fullmatch(w) else [x]
    return out


def _strip_wrappers(words: list) -> list:
    while words and words[0].rsplit("/", 1)[-1] in WRAPPERS:
        w = words.pop(0).rsplit("/", 1)[-1]
        while words and (words[0].startswith("-") or ASSIGN.match(words[0]) or (w == "timeout" and re.match(r"^\d+[smhd]?$", words[0]))):
            opt = words.pop(0)
            if (w, opt) in VALUED and words:
                words.pop(0)
    return words


def _assign(w: str, env: dict) -> None:
    k, _, v = ASSIGN.match(w).groups()
    env[k] = _expand(v, env)


def resolve(cmds: list[Simple], depth: int = 0, env: dict | None = None, known: tuple | None = None) -> list[Simple]:
    env = dict(env or {})
    aliases, funcs = (dict(known[0]), dict(known[1])) if known else ({}, {})
    loops: list[int] = []
    cases = 0
    out: list[Simple] = []
    defining, body, braces = None, [], 0
    for cmd in cmds:
        words = list(cmd.words)
        if defining is not None:
            if words == ["{"]:
                braces += 1
                if braces == 1:
                    continue
            elif words == ["}"]:
                braces -= 1
                if braces == 0:
                    funcs[defining], defining, body = body, None, []
                    continue
            if braces:
                body.append(cmd)
            continue
        if cmd.funcdef or (len(words) == 2 and words[0] == "function"):
            defining, braces = words[-1], 0
            continue
        if words in (["{"], ["}"]):
            continue
        if cmd.pattern and cases:
            continue
        if words and words[0] == "done":
            if loops:
                loops.pop()
            words = words[1:]
        while words and words[0] in KEYWORDS:
            if words[0] in ("while", "until"):
                loops.append(1)
            if words[0] == "esac":
                cases = max(0, cases - 1)
            words = words[1:]
        if words and words[0] == "case":
            cases += 1
            continue
        if words and words[0] == "for":
            items = words[words.index("in") + 1:] if "in" in words else []
            literal = items and not any("$" in w or "*" in w or "{" in w for w in items)
            loops.append(len(items) if literal else 1)
            if len(words) > 1 and items:
                env[words[1]] = _expand(items[0], env)
            continue
        cmd = Simple(words, cmd.piped, cmd.heredoc, bare=(cmd.bare or [True] * len(cmd.words))[len(cmd.words) - len(words):],
                     background=cmd.background)
        while words and ASSIGN.match(words[0]):
            _assign(words[0], env)
            words = words[1:]
            cmd = Simple(words, cmd.piped, cmd.heredoc, bare=cmd.bare[1:], background=cmd.background)
        if words and words[0] in ("export", "local", "declare", "readonly", "typeset") and all(ASSIGN.match(w) or w.startswith("-") for w in words[1:]):
            for w in words[1:]:
                if ASSIGN.match(w):
                    _assign(w, env)
            continue
        if words and words[0] == "alias":
            for w in words[1:]:
                if ASSIGN.match(w):
                    k, _, v = ASSIGN.match(w).groups()
                    aliases[k] = v
            continue
        if not words:
            continue
        words = _strip_wrappers(_words(cmd, env))
        if not words:
            continue
        times = 1
        for t in loops:
            times *= t
        if words[0] in aliases and depth < 4:
            words = aliases[words[0]].split() + words[1:]
        if words[0] in funcs and depth < 4:
            args = words[1:]
            fenv = {**env, "@": "\x00".join(args), "*": " ".join(args), **{str(k + 1): a for k, a in enumerate(args[:9])}}
            for inner in resolve(funcs[words[0]], depth + 1, fenv, (aliases, funcs)):
                inner.times *= times
                out.append(inner)
            continue
        if words[0] in ("bash", "sh", "zsh") and len(words) > 2 and words[1] == "-c" and depth < 4:
            for inner in resolve(commands(words[2]), depth + 1, env, (aliases, funcs)):
                inner.times *= times
                out.append(inner)
            continue
        out.append(Simple(words, cmd.piped, cmd.heredoc, times=times, background=cmd.background))
    return out


def simple_commands(text: str) -> list[Simple]:
    return resolve(commands(text))
