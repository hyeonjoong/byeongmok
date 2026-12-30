"""What sort of work a shell line does. Only what the line plainly says is used."""

from __future__ import annotations

import re
import shlex
from functools import lru_cache

_WRAP = re.compile(r"^(?:(?:[A-Za-z_]\w*=\S*|time|sudo|env|command|nohup|npx|bunx|uvx|(?:uv|poetry|pdm|hatch|pipenv) run|bundle exec|timeout(?: -\S+)* \S+|\S*python[\d.]*(?: -[A-Za-z])*? -m)\s+)+")
_TEST = re.compile(r"^(?:\S*/)?(?:pytest|py\.test|tox|nox|jest|vitest|mocha|rspec|phpunit|ctest|unittest|go test|cargo (?:test|nextest)|(?:npm|pnpm|yarn|bun)(?: run)? test|make (?:test|check)|(?:mvn|gradle|gradlew|dotnet|swift|deno|mix) test)\b(?![-/.])")
_INSTALL = re.compile(r"^(?:\S*/)?(?:pip3? install|uv (?:sync|pip install|add)|(?:npm|pnpm|yarn|bun) (?:install|ci|i|add)\b|brew install|apt(?:-get)? install|cargo (?:install|fetch)|bundle install|poetry (?:install|add))")
_BUILD = re.compile(r"^(?:\S*/)?(?:(?:make|cmake|ninja)(?![\w.-])|cargo (?:build|check|clippy)|go (?:build|vet)|(?:npm|pnpm|yarn|bun) run \S*build\S*|tsc|webpack|vite build|docker (?:build|compose build)|(?:mvn|gradle|gradlew|dotnet|swift|xcodebuild)\b)")
_HERE = re.compile(r"(?<!<)<<-?[ \t]*['\"\\]?([A-Za-z_]\w*)['\"]?")
_SLEEP = re.compile(r"(?:^|[;&|(\n]|\bthen|\bdo)[ \t]*sleep\s+(\d+(?:\.\d+)?)([smh]?)(?=\s|[;&|)]|$)")
# Flags of test runners that take the next word as their value.
_VALUED = {"-n", "-c", "-p", "-o", "-W", "--tb", "--maxfail", "--durations", "--timeout", "--rootdir", "--cov", "--color", "-j", "--jobs", "--reporter", "--config", "-count"}
_NARROW = re.compile(r"^(?:-k|-m|-t|-run|--testNamePattern|--grep|-g|--lf|--last-failed|--ff|--package|--filter|--only\w*)(?:=|$)|^-run=")
_EVERYTHING = {"tests", "tests/", "test", "test/", ".", "./...", "discover", "./tests", "./tests/", "--"}


def _plain(command: str) -> str:
    """The command without its here-documents. What stands after the end mark belongs to the command again."""
    out, end = [], ""
    for line in command.split("\n"):
        if end:
            if line.strip() == end:
                end = ""
            continue
        m = _HERE.search(line)
        if m:
            end = m[1]
            line = line[: m.start()] + line[m.end() :]
        out.append(line)
    return "\n".join(out)


def parts(command: str) -> list[str]:
    """The simple commands of a line, without wrappers such as 'uv run'. Text in quotes and here-documents is not split."""
    command = _plain(command).replace("\\\n", " ")
    kept: list[str] = []

    def keep(m: re.Match) -> str:
        kept.append(m[0])
        return f"\x00{len(kept) - 1}\x00"

    bare = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", keep, command)
    bare = re.sub(r"\d?>&\d|&>\S*|\d?>{1,2}\s*[^\s|;&]+", " ", bare)
    out = []
    for p in re.split(r"&&|\|\||[;|\n&]", bare):
        p = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m[1])], p).strip()
        if p:
            out.append(_WRAP.sub("", p))
    return out


def sleeps(command: str) -> float:
    """Seconds of plain 'sleep N' in a line, or 0 when it sleeps inside a loop, which stops as soon as its condition holds."""
    bare = re.sub(r"'[^']*'|\"[^\"]*\"", "''", _plain(command))
    if re.search(r"\b(?:while|until|for)\b", bare):
        return 0.0
    return sum(float(n) * {"m": 60, "h": 3600}.get(u, 1) for n, u in _SLEEP.findall(bare))


@lru_cache(maxsize=10_000)
def kind(command: str) -> str:
    ps = parts(command)
    for name, pattern in (("test", _TEST), ("install", _INSTALL), ("build", _BUILD)):
        if any(pattern.search(p) for p in ps):
            return name
    return "sleep" if sleeps(command) >= 1 else "shell"


def full_test(command: str) -> bool:
    """True when a line runs a whole test suite: a test runner with no file, name or filter given."""
    for p in parts(command):
        m = _TEST.search(p)
        if not m:
            continue
        try:
            words = shlex.split(p[m.end() :])
        except ValueError:
            return False
        skip = False
        for w in words:
            if skip:
                skip = False
            elif w == "-p" and m[0].endswith(("cargo test", "cargo nextest")):  # one package
                return False
            elif _NARROW.search(w):
                return False
            elif w in _VALUED:
                skip = True
            elif not w.startswith("-") and w not in _EVERYTHING:
                return False
        return True
    return False


def family(command: str) -> str:
    """The first words that name a command, such as 'git push'. Used to group permission questions."""
    ps = [p for p in parts(command) if not re.match(r"(?:cd|echo|export|set)\b", p)] or parts(command)
    if not ps:
        return "shell"
    words = ps[0].split()
    name = re.split(r"[\\/]", words[0])[-1]
    return f"{name} {words[1]}" if len(words) > 1 and re.fullmatch(r"[a-z][a-z-]*", words[1]) else name
