"""Find time that could have been saved. Every estimate uses only milliseconds that split.py charged to the calls in question,
so work that ran beside something longer is never counted, and one millisecond is never saved twice."""

from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass, field
from itertools import accumulate

from . import shell
from .read import EDIT_TOOLS, Call
from .split import Lane, guessed, run_ms

SLOW = 5000  # a repeated command is worth a line from here on
SLOW_TESTS = 10_000
LONG_SLEEP = 5
LARGE = 40_000  # characters
WAIT_CAP = 5 * 60_000  # a longer permission wait says that nobody was there; only this much of it is counted


@dataclass
class Finding:
    sort: str
    title: str
    saved: int | None  # ms, None when it cannot be known
    why: str
    fix: str
    calls: list[Call] = field(default_factory=list)
    agent: str = ""
    main: bool = True


def sec(ms: float) -> str:
    return f"{ms / 1000:.1f} s"


def _same(text: str) -> str:
    """Output without times, so that '3 passed in 1.21s' equals '3 passed in 1.19s'."""
    return re.sub(r"\d+(?:\.\d+)?\s?(?:ms|s|sec|seconds|m)\b|\d\d:\d\d(?::\d\d)?(?:\.\d+)?", "T", text).strip()


def _empty(text: str) -> bool:
    return not text.strip() or bool(re.fullmatch(r"\((?:\w+ completed with )?no output\)", text.strip(), re.I))


def _turns(calls: list[Call]) -> list[list[Call]]:
    """Calls grouped by the message that made them, in order."""
    out: list[list[Call]] = []
    for c in calls:
        if out and out[-1][0].message == c.message:
            out[-1].append(c)
        else:
            out.append([c])
    return out


def _target(c: Call) -> str:
    key = {"Read": "file_path", "WebFetch": "url", "WebSearch": "query", "Grep": "pattern", "Glob": "pattern"}.get(c.name)
    v = c.input.get(key) if key else None
    return v if isinstance(v, str) and len(v) >= 4 else ""


class _Said:
    """All text of a session in one string, so that a search is one step and not one per message."""

    def __init__(self, said: list[tuple[int, str, bool]]):
        self.times = [at for at, _, _ in said]  # in order, as read.py sorts by time
        self.ends = [0, *accumulate(len(text) + 1 for _, text, _ in said)]
        self.all = "\0".join(text for _, text, _ in said)
        self.typed = [(at, text) for at, text, typed in said if typed]

    def has(self, text: str, before: int) -> bool:
        return self.all.find(text, 0, self.ends[bisect_left(self.times, before)]) >= 0


def _known(said: _Said, c: Call, before: int) -> bool:
    """True when what the call asks for had already appeared in the session before a moment."""
    t = _target(c)
    forms = {t, t.replace("\\", "/")}
    if c.name == "Read":
        tail = re.split(r"[\\/]", t)
        if len(tail) > 2:
            forms |= {"/".join(tail[-2:]), "\\".join(tail[-2:])}
    elif c.name in ("Grep", "Glob") and isinstance(c.input.get("path"), str):
        if not said.has(c.input["path"], before):
            return False
    name = re.split(r"[\\/]", t)[-1] if c.name == "Read" else ""
    whole = re.compile(rf"(?<![\w./\\-]){re.escape(name)}(?![\w-])") if len(name) > 4 else None
    return any(said.has(f, before) for f in forms) or bool(whole) and any(at < before and whole.search(text) for at, text in said.typed)


def serial(lane: Lane) -> list[Finding]:
    turns, said = _turns(lane.agent.calls), _Said(lane.agent.said)
    trips = sorted(sum(lane.owned.get(t[0].message, {}).values()) for t in turns)
    typical = trips[(len(trips) - 1) // 4] if trips else 0
    out: list[Finding] = []
    group: list[Call] = []
    asked: set[str] = set()  # targets and results of the group
    results: list[str] = []

    def close() -> None:
        if len(group) < 2:
            return
        runs = [run_ms(lane, c) for c in group]
        trip = [min(typical, sum(lane.owned.get(c.message, {}).values())) for c in group[1:]]
        saved = sum(runs) - max(runs) + sum(trip)
        if saved < 1000:
            return
        why = (
            f"{len(group)} look-ups in a row, one per message. What each asked for had been mentioned before the first one, and not in the results between. "
            f"Together they would take as long as the slowest ({sec(max(runs))} instead of {sec(sum(runs))}) and need {len(group) - 1} fewer model turns, "
            f"counted at no more than {sec(typical)} each, a fast turn in this session."
        )
        out.append(Finding("one after another", f"{len(group)} independent look-ups ran one after another", saved, why, "Ask for them in one message, so that they run side by side.", list(group)))

    for i, t in enumerate(turns):
        c = t[0]
        fits = len(t) == 1 and bool(_target(c)) and not c.unfinished
        if fits and group and turns[i - 1][-1] is group[-1]:
            name = re.split(r"[\\/]", _target(c))[-1]
            between = _target(c) in asked or any(name in text for text in results)
            spoken = any(group[-1].asked < at < c.asked for at, _ in said.typed)
            if not between and not spoken and _known(said, c, group[0].asked):
                group.append(c)
                asked.add(_target(c))
                results.append(c.result)
                continue
        close()
        group, asked, results = ([c], {_target(c)}, [c.result]) if fits else ([], set(), [])
    close()
    return out


def _edits(lane: Lane) -> list[Call]:
    return [c for c in lane.agent.calls if c.name in EDIT_TOOLS and not c.failed and c.permission != "refused"]


def repeated(lane: Lane) -> tuple[list[Finding], set[str]]:
    edits, used = [c.end for c in _edits(lane)], set()
    by: dict[str, list[Call]] = {}
    for c in lane.agent.calls:
        if c.command and not c.unfinished and not c.task and c.permission != "refused" and not shell.sleeps(c.command):
            by.setdefault(" ".join(c.command.split()), []).append(c)
    out = []
    for calls in by.values():
        again = []
        for a, b in zip(calls, calls[1:], strict=False):
            if run_ms(lane, b) >= SLOW and not _empty(a.result) and _same(a.result) == _same(b.result) and not any(a.asked <= e <= b.end for e in edits):
                again.append(b)
        if again:
            saved = sum(run_ms(lane, c) for c in again)
            used |= {c.id for c in again}
            why = f"{len(again)} time{'s' if len(again) > 1 else ''} the command gave the same output as the run before it, with no file edit between the two. Only these repeats are counted. A change made by another shell command would not be noticed here."
            out.append(Finding("same command again", f"a slow command repeated {len(again)} time{'s' if len(again) > 1 else ''} with the same result", saved, why, "Keep the output, in a file if it is long, and read it again from there.", again))
    return out, used


def full_tests(lane: Lane, used: set[str]) -> list[Finding]:
    edits = _edits(lane)
    runs = [c for c in lane.agent.calls if c.command and c.id not in used and not c.unfinished and c.permission != "refused" and shell.full_test(c.command) and run_ms(lane, c) >= SLOW_TESTS]
    small = []
    for a, b in zip(runs, runs[1:], strict=False):
        files = {str(e.input.get("file_path") or e.input.get("notebook_path")) for e in edits if a.end <= e.end <= b.asked}
        if 1 <= len(files) <= 2:
            small.append(b)
    if len(small) < 2:
        return []
    counted = [c for c in small if c is not runs[-1]]  # the last full run is worth having
    if not counted:
        return []
    spent = sum(run_ms(lane, c) for c in counted)
    why = (
        f"The whole suite ran {len(runs)} times for {SLOW_TESTS // 1000} s or more (repeats without an edit are not in this count), {len(small)} of them after edits to one or two files. The last run is kept. "
        f"The earlier {len(counted)} after small edits took {sec(spent)}. Half of that is counted, which is an assumption, because how long the matching tests alone would take is not in the transcript."
    )
    return [Finding("full tests after small edits", f"the full test suite ran after {len(small)} small edits", spent // 2, why, "Run the tests of the changed files while editing, and the whole suite once at the end.", counted)]


def polling(lane: Lane) -> list[Finding]:
    groups: list[list[Call]] = []
    previous = None
    for c in lane.agent.calls:
        if c.command and not c.unfinished and not c.task and shell.sleeps(c.command) >= LONG_SLEEP:
            if groups and previous is groups[-1][-1]:
                groups[-1].append(c)
            else:
                groups.append([c])
        previous = c
    out = []
    waits = [g for g in groups if len(g) > 1 or shell.sleeps(g[0].command) >= 30]
    if waits:
        saved = sum(min(round(shell.sleeps(g[-1].command) * 1000), run_ms(lane, g[-1])) // 2 for g in waits)
        slept = sum(min(round(shell.sleeps(c.command) * 1000), run_ms(lane, c)) for g in waits for c in g)
        n = sum(map(len, waits))
        why = (
            f"{n} command{'s' if n > 1 else ''} slept for {sec(slept)} in {len(waits)} wait{'s' if len(waits) > 1 else ''}. Most of that may have been needed. "
            "Only half of the last sleep of each wait is counted. That is an assumption: what was waited for ended at an unknown moment during it."
        )
        out.append(Finding("sleep", "waiting with a fixed sleep", saved, why, "Wait for the condition itself (until ...; do sleep 1; done), or run the job in the background and be told when it ends.", [c for g in waits for c in g]))
    return out


def permissions(lane: Lane) -> list[Finding]:
    by: dict[str, list[Call]] = {}
    for c in lane.agent.calls:
        if c.permission in ("asked", "refused") or lane.owned.get(c.id, {}).get("permission"):
            by.setdefault(shell.family(c.command) if c.command else c.name, []).append(c)
    out = []
    for name, calls in by.items():
        asked = [c for c in calls if c.permission != "refused"]
        if len(asked) < 2:
            continue
        waits = [lane.owned.get(c.id, {}).get("permission", 0) for c in asked]
        blurred = sum(1 for c in asked if "mixed" in lane.owned.get(c.id, {}))
        saved = sum(min(w, WAIT_CAP) for w in waits[1:])
        guesses = sum(map(guessed, asked))
        why = f"Permission was asked{', or seems to have been asked,' if guesses else ''} {len(asked)} times for {name}. The first wait is not counted, the later ones are."
        if any(w > WAIT_CAP for w in waits[1:]):
            why += " Of a wait longer than 5 minutes only 5 minutes count."
        if guesses:
            why += f" In {guesses} of them it is a guess: writing one file took 3 s or more and no record says why. A hook could be the reason too."
        if blurred:
            why += f" In {blurred} of them the wait cannot be told from the run, so they count as 0."
        out.append(Finding("permission", f"{len(asked)} {'likely ' if guesses else ''}permission questions of the same kind: {name}", saved if waits[1:] and (saved or not blurred) else None, why, "If this kind of command is safe in this project, allow it in the permission settings.", asked))
    return out


def large(lane: Lane) -> list[Finding]:
    big = [c for c in lane.agent.calls if len(c.result) >= LARGE]
    if not big:
        return []
    total = sum(len(c.result) for c in big)
    why = f"{len(big)} result{'s' if len(big) > 1 else ''} of {LARGE:,} characters or more, {total:,} together. They stay in the context and are sent again with every later request. The transcript does not show how much time that costs, so none is claimed."
    return [Finding("large output", "large outputs filled the context", None, why, "Send long output to a file and read the part that is needed.", big)]


def find(lane: Lane, name: str, main: bool = True) -> list[Finding]:
    again, used = repeated(lane)
    waits = polling(lane)
    used |= {c.id for f in waits for c in f.calls}  # a line can sleep and test, and is counted once
    out = serial(lane) + again + full_tests(lane, used) + waits + permissions(lane) + large(lane)
    for f in out:
        f.agent, f.main = name, main
    return out
