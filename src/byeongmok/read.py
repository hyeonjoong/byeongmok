"""Read a transcript file into messages, tool calls and gaps. All times are whole milliseconds since 1970."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from . import shell

PERSON_TOOLS = {"AskUserQuestion", "ExitPlanMode"}
AGENT_TOOLS = {"Agent", "Task"}
WAIT_TOOLS = {"TaskOutput", "BashOutput", "AgentOutputTool", "Monitor"}
READ_TOOLS = {"Read", "Grep", "Glob", "LS", "NotebookRead"}
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
WEB_TOOLS = {"WebFetch", "WebSearch"}
LONG = 15 * 60_000  # longer than this without a sign of life is not believed to be work


class ReadError(Exception):
    pass


@dataclass
class Call:
    id: str
    name: str
    input: dict
    message: str
    asked: int  # the model had finished writing the call
    started: int | None = None  # "call-started" record, present in some sessions only
    end: int | None = None
    ran: int | None = None  # duration written by the tool itself
    result: str = ""
    failed: bool = False
    permission: str = "unknown"  # unknown, rule, asked, refused
    task: str = ""  # id of the background command or subagent it started
    unfinished: bool = False

    @property
    def command(self) -> str:
        return str(self.input.get("command") or "") if self.name in ("Bash", "PowerShell") else ""

    @property
    def kind(self) -> str:
        n = self.name
        if n in ("Bash", "PowerShell"):
            return shell.kind(self.command)
        if n in PERSON_TOOLS:
            return "reply"
        if n in AGENT_TOOLS:
            return "subagents"
        if n in WAIT_TOOLS:
            return "background"
        for group, name in ((READ_TOOLS, "read"), (EDIT_TOOLS, "edit"), (WEB_TOOLS, "web")):
            if n in group:
                return name
        return "mcp" if n.startswith("mcp__") else "tool"

    @property
    def text(self) -> str:
        for k in ("command", "file_path", "notebook_path", "path", "url", "query", "pattern", "description", "skill"):
            if isinstance(self.input.get(k), str):
                return self.input[k]
        return ""


@dataclass
class Span:
    """A stretch of time with a possible reason. Several can overlap; split.py decides which one counts."""

    start: int
    end: int
    what: str
    owner: str = ""


@dataclass
class Gap:
    """Nothing was going on in this agent until the next message arrived."""

    start: int
    end: int
    by: str  # person, notice, other
    task: str = ""


@dataclass
class Agent:
    name: str
    start: int
    end: int
    spans: list[Span] = field(default_factory=list)
    gaps: list[Gap] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    said: list[tuple[int, str, bool]] = field(default_factory=list)  # time, text, typed by the person
    bad_lines: int = 0
    backwards: int = 0  # records much older than one written before them
    inline_sidechain: int = 0
    copied: int = 0  # records left out because a file read before has them too
    versions: set[str] = field(default_factory=set)


def when(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if not 1971 <= t.year <= 9000:
        return None
    return round((t if t.tzinfo else t.replace(tzinfo=UTC)).timestamp() * 1000)


def _blocks(row: dict) -> list[dict]:
    m = row.get("message")
    c = m.get("content") if isinstance(m, dict) else None
    if isinstance(c, str):
        return [{"type": "text", "text": c}]
    return [b for b in c if isinstance(b, dict)] if isinstance(c, list) else []


def _plain(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict))
    return ""


def _number(v: object) -> float | None:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1e10 else None


def _finish(call: Call, at: int, row: dict, block: dict) -> None:
    call.end, call.unfinished = at, False
    call.result = _plain(block.get("content"))
    call.failed = bool(block.get("is_error"))
    r = row.get("toolUseResult")
    if isinstance(r, dict):
        ms, s = _number(r.get("durationMs")), _number(r.get("durationSeconds"))
        call.ran = round(ms) if ms is not None else round(s * 1000) if s is not None else None
        call.task = str(r.get("backgroundTaskId") or r.get("agentId") or "")
    p = row.get("permissionDecision")
    if row.get("toolDenialKind") == "user-rejected":
        call.permission = "refused"
    elif isinstance(p, dict):
        call.permission = "asked" if p.get("source") == "user_temporary" or p.get("grantScope") else "rule"


def read(path: Path, name: str = "main agent", sub: bool = False, done: set[str] | None = None) -> Agent:
    """done holds the ids of records in files read before. Those are left out here, and the new ids are added to it."""
    rows: list[tuple[int, dict]] = []
    seen: set[str] = set()
    bad = inline = backwards = newest = copied = 0
    try:
        with path.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    bad += 1
                    continue
                if not isinstance(row, dict) or row.get("type") not in ("user", "assistant", "system", "api-request", "call-started"):
                    continue
                at = when(row.get("timestamp"))
                if at is None:
                    bad += row["type"] in ("user", "assistant")
                    continue
                uuid = str(row.get("uuid") or "")
                if uuid in seen:
                    continue
                if row.get("isSidechain") and not sub:
                    inline += 1
                    continue
                if uuid:
                    seen.add(uuid)
                if done and uuid in done:
                    copied += 1
                    continue
                backwards += at < newest - 60_000
                newest = max(newest, at)
                rows.append((at, row))
    except OSError as e:
        raise ReadError(f"{path.name} cannot be read: {e.strerror or e}") from e
    talk = [at for at, r in rows if r["type"] in ("user", "assistant")]
    if not talk and copied:
        raise ReadError(f"{path.name} has only records that another file has too.")
    if not talk and inline:
        raise ReadError(f"{path.name} has only records of a subagent. Give the file of the main session.")
    if not talk:
        raise ReadError(f"{path.name} has no messages with a time, so there is nothing to measure.")
    if done is not None:
        done |= seen
    rows.sort(key=lambda x: x[0])  # parallel records are not always written in order; the sort keeps ties as they were
    first, last = min(talk), max(talk)
    rows = [(at, r) for at, r in rows if first <= at <= last]
    a = Agent(name, first, last, bad_lines=bad, backwards=backwards, inline_sidechain=inline, copied=copied)
    calls: dict[str, Call] = {}
    waiting: dict[str, Call] = {}  # no result yet
    ready = first  # since when the model could have been working
    message, row_at, request = "", first, None
    for at, r in rows:
        kind = r["type"]
        if isinstance(r.get("version"), str):
            a.versions.add(r["version"])
        if kind == "api-request":
            if sub or not str(r.get("querySource") or "").startswith("agent:"):
                request = at if request is None else request
        elif kind == "call-started":
            c = calls.get(str(r.get("toolUseId")))
            if c:
                c.started = max(at, c.asked)
        elif kind == "system":
            if r.get("subtype") == "api_error":
                pause = _number(r.get("retryInMs")) or 0
                a.spans.append(Span(min(ready, at), min(at + round(pause), last), "api"))
                ready, request, message = min(at + round(pause), last), None, ""
            elif r.get("subtype") == "compact_boundary":
                meta = r.get("compactMetadata") if isinstance(r.get("compactMetadata"), dict) else {}
                took = 0 if meta.get("precomputed") else round(_number(meta.get("durationMs")) or 0)
                begin = max(ready, at - took)
                a.spans.append(Span(begin, at, "compact"))
                if meta.get("trigger") == "manual" and begin > ready:
                    a.gaps.append(Gap(ready, begin, "person"))
                ready, request, message = at, None, ""
        elif kind == "assistant":
            if r.get("isApiErrorMessage"):
                a.spans.append(Span(min(ready, at), at, "api"))
                ready, request, message = at, None, ""
                continue
            m = r.get("message") if isinstance(r.get("message"), dict) else {}
            mid = str(m.get("id") or r.get("requestId") or r.get("uuid") or at)
            begin = row_at if mid == message else ready
            if mid != message and request is not None and ready <= request <= at:
                begin = request
            for c in [c for c in waiting.values() if c.message != mid]:  # the model went on, so nothing runs any more
                c.end, c.unfinished = at, True
                del waiting[c.id]
            blocks = _blocks(r)
            thinking = bool(blocks) and all(b.get("type") in ("thinking", "redacted_thinking") for b in blocks)
            a.spans.append(Span(min(begin, at), at, "think" if thinking else "write", mid))
            for b in blocks:
                if b.get("type") == "tool_use" and b.get("id"):
                    i = b.get("input") if isinstance(b.get("input"), dict) else {}
                    c = Call(str(b["id"]), str(b.get("name") or "tool"), i, mid, at)
                    calls[c.id] = waiting[c.id] = c
                    a.said.append((at, json.dumps(i, ensure_ascii=False), False))
                elif b.get("type") == "text":
                    a.said.append((at, str(b.get("text") or ""), False))
            message, row_at, ready, request = mid, at, at, None
        else:
            blocks = _blocks(r)
            results = [b for b in blocks if b.get("type") == "tool_result"]
            for b in results:
                c = calls.get(str(b.get("tool_use_id")))
                if c and (c.end is None or c.unfinished):
                    _finish(c, at, r, b)
                    waiting.pop(c.id, None)
                    a.said.append((at, c.result, False))
            if not results:
                text = _plain(blocks)
                stopped = text.startswith("[Request interrupted")
                if stopped:
                    if not waiting:
                        a.spans.append(Span(ready, at, "think"))
                else:
                    origin = r.get("origin").get("kind") if isinstance(r.get("origin"), dict) else None
                    task = re.search(r"<task-id>([^<]*)</task-id>", text)
                    notice = origin == "task-notification" or text.lstrip().startswith("<task-notification>")
                    by = "notice" if notice else "other" if r.get("isMeta") or r.get("isCompactSummary") or origin not in (None, "human") else "person"
                    if by == "person" and a.gaps and a.gaps[-1].by == "other" and a.gaps[-1].end == ready and at - ready < 1000:
                        a.gaps[-1].by = "person"  # a slash command writes a record of its own just before the message
                    a.gaps.append(Gap(ready, at, by, task[1] if task and notice else ""))
                    a.said.append((at, text, by == "person"))
                # Stopped by the person, or the program ended and the session was resumed: no result was written.
                # After a long silence the call ends with the last sign of life. A result that still comes replaces this.
                dead = not stopped and at - ready > LONG
                if dead or stopped or not r.get("isMeta"):
                    for c in waiting.values():
                        c.end, c.unfinished = max(ready, c.asked) if dead else at, True
                    waiting.clear()
            ready, request = at, None
    for c in calls.values():
        if c.end is None:
            c.end, c.unfinished = last, True
        c.end = max(c.end, c.asked)
        if c.started is not None:
            c.started = min(c.started, c.end)
    a.calls = list(calls.values())
    return a


def read_session(path: Path, done: set[str] | None = None) -> tuple[Agent, list[Agent], int]:
    """The main agent, its subagents in order of start, and how many subagent files could not be used."""
    main, subs, skipped = read(path, done=done), [], 0
    for f in sorted((path.parent / path.stem / "subagents").rglob("agent-*.jsonl")):
        try:
            s = read(f, sub=True, done=done)
        except ReadError:
            skipped += 1
            continue
        title = ""
        try:
            meta = json.loads(f.with_name(f.stem + ".meta.json").read_text(encoding="utf-8"))
            title = str(meta.get("description") or "")
        except (OSError, ValueError, AttributeError):
            pass
        s.name = title
        subs.append(s)
    subs.sort(key=lambda s: s.start)
    return main, subs, skipped
