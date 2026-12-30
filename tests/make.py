"""Build invented transcripts. Times are seconds after an invented start."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

ZERO = datetime(2026, 3, 2, 9, 0, 0, tzinfo=UTC)


class Script:
    def __init__(self, sub: bool = False):
        self.rows: list[dict] = []
        self.sub = sub
        self.n = 0

    def row(self, at: float, kind: str, **more) -> Script:
        self.n += 1
        stamp = (ZERO + timedelta(seconds=at)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        self.rows.append({"type": kind, "uuid": f"{'s' if self.sub else 'm'}{self.n}", "timestamp": stamp, "isSidechain": self.sub, **more})
        return self

    def person(self, at: float, text: str, **more) -> Script:
        return self.row(at, "user", message={"role": "user", "content": text}, **more)

    def model(self, at: float, message: str, kind: str = "text", **block) -> Script:
        return self.row(at, "assistant", message={"id": message, "role": "assistant", "content": [{"type": kind, **block}]})

    def think(self, at: float, message: str) -> Script:
        return self.model(at, message, "thinking", thinking="")

    def say(self, at: float, message: str, text: str = "ok") -> Script:
        return self.model(at, message, text=text)

    def call(self, at: float, message: str, id: str, name: str, **input) -> Script:
        return self.model(at, message, "tool_use", id=id, name=name, input=input)

    def result(self, at: float, id: str, text: str = "done", error: bool = False, **more) -> Script:
        return self.row(at, "user", message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": id, "content": text, "is_error": error}]}, **more)

    def write(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in self.rows), encoding="utf-8")
        return path


def example() -> tuple[Script, Script]:
    """The session in examples/. test_example.py lists its parts, worked out by hand."""
    asked = {"permissionDecision": {"decision": "accept", "source": "user_temporary"}}
    s = Script()
    s.person(0, "Fix the rounding bug. Look at src/money.py, src/tax.py and tests/test_money.py first.")
    s.think(4, "m1").call(5, "m1", "c1", "Read", file_path="/work/shop/src/money.py").result(5.1, "c1", "def total(x): return round(x)")
    s.call(7.1, "m2", "c2", "Read", file_path="/work/shop/src/tax.py").result(7.2, "c2", "RATE = 0.1")
    s.call(9.2, "m3", "c3", "Read", file_path="/work/shop/tests/test_money.py").result(9.3, "c3", "def test_total(): ...")
    s.think(12.3, "m4").call(14.3, "m4", "c4", "Edit", file_path="/work/shop/src/money.py").result(14.4, "c4")
    s.call(16.4, "m5", "c5", "Bash", command="pytest").result(56.4, "c5", "2 failed, 10 passed in 39.71s", error=True)
    s.call(58.4, "m6", "c6", "Edit", file_path="/work/shop/src/money.py").result(58.5, "c6")
    s.call(60.5, "m7", "c7", "Bash", command="pytest").result(100.5, "c7", "1 failed, 11 passed in 39.64s", error=True)
    s.call(102.5, "m8", "c8", "Edit", file_path="/work/shop/src/tax.py").result(102.6, "c8")
    s.call(104.6, "m9", "c9", "Bash", command="pytest").result(144.6, "c9", "12 passed in 39.80s")
    s.call(146.6, "m10", "c10", "Bash", command="pytest").result(186.6, "c10", "12 passed in 39.75s")
    s.call(188.6, "m11", "c11", "Bash", command="GIT_TOKEN=abc123example git push origin rounding")
    s.row(208.6, "call-started", toolUseId="c11", name="Bash")
    s.result(211.6, "c11", "pushed", **asked)
    s.call(213.6, "m12", "c12", "Agent", description="Check the invoices", prompt="Check the invoice module")
    s.result(213.7, "c12", "started", toolUseResult={"status": "async_launched", "agentId": "a1"})
    s.say(215.7, "m13", "A helper is checking the invoices.")
    s.person(245.8, "<task-notification><task-id>a1</task-id></task-notification>", origin={"kind": "task-notification"})
    s.row(246.8, "system", subtype="api_error", retryInMs=2000, retryAttempt=1)
    s.say(252.8, "m14", "Invoices are fine.")
    s.person(282.8, "Good.").say(286.8, "m15", "Anything else?")
    s.person(1486.8, "Is the CI green?")
    s.call(1488.8, "m16", "c13", "Bash", command="sleep 30 && gh run view 7").result(1520.8, "c13", "in progress")
    s.call(1522.8, "m17", "c14", "Bash", command="sleep 30 && gh run view 7").result(1554.8, "c14", "success")
    s.say(1557.8, "m18", "CI is green.")
    h = Script(sub=True)
    h.person(213.7, "Check the invoice module")
    h.call(217.7, "h1", "k1", "Grep", pattern="round").result(218.7, "k1", "invoice.py:3")
    h.call(221.7, "h2", "k2", "Bash", command="pytest tests/test_invoice.py").result(241.7, "k2", "4 passed in 19.52s")
    h.say(245.7, "h3", "Fine.")
    return s, h


def write_example(folder: Path) -> Path:
    s, h = example()
    path = s.write(folder / "example.jsonl")
    sub = h.write(folder / "example" / "subagents" / "agent-a1.jsonl")
    sub.with_name("agent-a1.meta.json").write_text('{"agentType": "general-purpose", "description": "Check the invoices"}\n', encoding="utf-8")
    return path


if __name__ == "__main__":
    print(write_example(Path(__file__).parent.parent / "examples"))
