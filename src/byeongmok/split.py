"""Give every millisecond of a session to exactly one part.

Work overlaps: two commands run side by side, a tool starts while the model is still writing the next call.
At each moment one span is charged. The order is:
1. the model, a compaction or a failed request, because nothing else can go on before they are done
2. a running tool, or a question to the person. Of several, the one that ends last, since the agent waited for that one
3. a call that was written but had not started
4. a gap between two turns
What is left is "unclear". The parts therefore add up to the total by construction.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field

from .read import EDIT_TOOLS, LONG, READ_TOOLS, Agent, Call, Gap, Span

IDLE_AFTER = 5 * 60_000

# key: (group, label)
PARTS = {
    "think": ("model", "model: thinking"),
    "write": ("model", "model: writing text and calls"),
    "compact": ("model", "model: compacting the context"),
    "test": ("tool", "tool: tests"),
    "build": ("tool", "tool: build and checks"),
    "install": ("tool", "tool: installing packages"),
    "sleep": ("tool", "tool: sleep"),
    "shell": ("tool", "tool: other shell commands"),
    "read": ("tool", "tool: reading and searching files"),
    "edit": ("tool", "tool: editing files"),
    "web": ("tool", "tool: web"),
    "mcp": ("tool", "tool: MCP servers"),
    "tool": ("tool", "tool: other"),
    "subagents": ("agents", "waiting for subagents"),
    "background": ("agents", "waiting for background commands"),
    "permission": ("person", "person: permission"),
    "reply": ("person", "person: reply or answer"),
    "mixed": ("person", "permission and run, cannot be separated"),
    "api": ("api", "API errors and retry waits"),
    "idle": ("idle", "idle"),
    "unclear": ("idle", "unclear"),
}


@dataclass
class Slice:
    start: int
    end: int
    part: str
    owner: str = ""

    @property
    def ms(self) -> int:
        return self.end - self.start


@dataclass
class Lane:
    agent: Agent
    slices: list[Slice]
    owned: dict[str, dict[str, int]] = field(default_factory=dict)  # owner -> part -> ms

    @property
    def total(self) -> int:
        return sum(s.ms for s in self.slices)

    def parts(self) -> dict[str, int]:
        out = dict.fromkeys(PARTS, 0)
        for s in self.slices:
            out[s.part] += s.ms
        return {k: v for k, v in out.items() if v}


def call_spans(c: Call) -> list[tuple[int, Span]]:
    """(order, span) for one call. Order 1 is running or being asked, order 2 is not started yet."""
    a, b, kind = c.asked, c.end, c.kind
    if b <= a:
        return []
    if kind == "reply":
        return [(1, Span(a, b, "reply", c.id))]
    if c.permission == "refused":
        return [(1, Span(a, b, "permission", c.id))]
    begin = c.started
    if begin is None and c.ran is not None:
        begin = max(a, b - c.ran)
    quick = c.name in READ_TOOLS | EDIT_TOOLS
    if begin is None:
        if c.permission == "asked":
            return [(1, Span(a, b, "permission" if quick else "mixed", c.id))]
        if c.permission == "unknown" and c.name in EDIT_TOOLS and b - a >= 3000 and not c.unfinished:
            return [(1, Span(a, b, "permission", c.id))]  # writing one file does not take seconds
        begin = a
    out = [(1, Span(a, begin, "permission", c.id)) if c.permission == "asked" else (2, Span(a, begin, "unclear", c.id))]
    measured = c.started is not None or c.ran is not None
    believable = measured or b - begin <= LONG or kind in ("subagents", "background")
    out.append((1, Span(begin, b, kind if believable else "unclear", c.id)))
    return [(o, s) for o, s in out if s.end > s.start]


def _minus(a: int, b: int, busy: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The pieces of [a, b] that no busy stretch covers. busy is sorted and does not overlap."""
    out = []
    for x, y in busy:
        if y <= a:
            continue
        if x >= b:
            break
        if x > a:
            out.append((a, x))
        a = max(a, y)
    if a < b:
        out.append((a, b))
    return out


def union(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for a, b in sorted(s for s in spans if s[1] > s[0]):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def sweep(start: int, end: int, spans: list[tuple[int, Span]]) -> list[Slice]:
    """Cut [start, end] into slices. The lowest order wins, then the span that ends last, then the later one in the list."""
    clipped = []
    for i, (order, s) in enumerate(spans):
        a, b = max(s.start, start), min(s.end, end)
        if b > a:
            clipped.append((a, b, order, -i, s))
    clipped.sort(key=lambda x: x[0])
    marks = sorted({start, end, *(c[0] for c in clipped), *(c[1] for c in clipped)})
    out: list[Slice] = []
    active: list[tuple] = []
    n = 0
    for a, b in zip(marks, marks[1:], strict=False):
        while n < len(clipped) and clipped[n][0] <= a:
            x, y, order, i, s = clipped[n]
            heapq.heappush(active, (order, -y, i, n, s))
            n += 1
        while active and -active[0][1] <= a:
            heapq.heappop(active)
        part, owner = (active[0][4].what, active[0][4].owner) if active else ("unclear", "")
        if out and out[-1].part == part and out[-1].owner == owner:
            out[-1].end = b
        else:
            out.append(Slice(a, b, part, owner))
    return out


def split(agent: Agent, subs: list[Lane] | None = None, idle_after: int = IDLE_AFTER, sub: bool = False) -> Lane:
    subs = subs or []
    end = max([agent.end, *(lane.agent.end for lane in subs)])
    spans: list[tuple[int, Span]] = []
    for s in agent.spans:
        what = "unclear" if s.end - s.start > LONG and s.what in ("think", "write", "api") else s.what
        spans.append((0, Span(s.start, s.end, what, s.owner)))
    for c in agent.calls:
        spans += call_spans(c)
    busy = union([(s.start, s.end) for lane in subs for s in lane.slices if s.part != "idle"])
    tasks = {c.task: c for c in agent.calls if c.task}
    gaps = list(agent.gaps)
    if end > agent.end:
        gaps.append(Gap(agent.end, end, "other"))
    for g in gaps:
        left = _minus(g.start, g.end, busy)
        spans += [(3, Span(a, b, "subagents")) for a, b in _minus(g.start, g.end, left)]
        started = tasks.get(g.task)
        if g.by == "notice" and started:
            what = "subagents" if started.kind == "subagents" else "background"
        elif not sub and sum(b - a for a, b in left) <= idle_after:
            what = "reply" if g.by == "person" else "unclear"
        else:
            what = "idle"
        spans += [(3, Span(a, b, what, started.id if what == "background" else "")) for a, b in left]
    slices = sweep(agent.start, end, spans)
    lane = Lane(agent, slices)
    for s in slices:
        if s.owner:
            mine = lane.owned.setdefault(s.owner, {})
            mine[s.part] = mine.get(s.part, 0) + s.ms
    return lane


def guessed(c: Call) -> bool:
    """True when an edit counts as a permission wait only because it took long."""
    return c.permission == "unknown" and any(s.what == "permission" for _, s in call_spans(c))


def waited(c: Call) -> int:
    """Time between the written call and its start, as far as the transcript tells."""
    return sum(s.end - s.start for _, s in call_spans(c) if s.what != c.kind)


def run_ms(lane: Lane, c: Call) -> int:
    """Time charged to a call while it ran, without waiting for permission."""
    return lane.owned.get(c.id, {}).get(c.kind, 0)
