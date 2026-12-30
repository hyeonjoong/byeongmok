"""The invented session of make.example(). Every number here was added up by hand from its times, not copied from a run."""

import json
from pathlib import Path

import pytest
from make import write_example

from byeongmok.cli import main
from byeongmok.report import session

# thinking: 0-4, 9.3-12.3
# writing: 4-5, eleven times 2.0 for m2 to m12, m13 2.0, m14 248.8-252.8, m15 4.0, m16 2.0, m17 2.0, m18 3.0
# subagents: the Agent call 0.1, then 215.7-245.8. API: 245.8 to the error at 246.8 plus 2 s pause.
PARTS = {
    "think": 7_000, "write": 40_000, "read": 300, "edit": 300, "test": 160_000, "sleep": 64_000, "shell": 3_000,
    "subagents": 30_200, "permission": 20_000, "reply": 30_000, "api": 3_000, "idle": 1_200_000,
}  # fmt: skip


@pytest.fixture
def path(tmp_path):
    return write_example(tmp_path)


def test_parts(path):
    d = session(path)
    assert d["parts_ms"] == PARTS
    assert d["total_ms"] == sum(PARTS.values()) == 1_557_800


def test_subagent(path):
    (s,) = session(path)["subagents"]
    assert s["name"] == "subagent 1: Check the invoices"
    assert s["parts_ms"] == {"write": 4_000 + 3_000 + 4_000, "read": 1_000, "test": 20_000}


def test_findings(path):
    found = {f["sort"]: f["saved_ms"] for f in session(path)["findings"]}
    assert found == {
        "same command again": 40_000,  # the run at 146.6
        "full tests after small edits": 20_000,  # half of the run at 60.5
        "sleep": 15_000,  # half of the last 30 s
        "one after another": 4_200,  # three reads of 0.1 s as one, and two turns of 2.0 s
    }
    assert session(path)["saved_ms"] == 79_200


def test_printed_text(path, capsys):
    assert main([str(path)]) == 0
    out = capsys.readouterr().out
    assert "  tool: tests                               2 min 40 s   10.3%         44.7%\n" in out
    assert "  person: permission                              20 s    1.3%          5.6%\n" in out
    assert "  total                                    25 min 58 s  100.0%        100.0%\n" in out
    assert "a slow command repeated 1 time with the same result (about 40.0 s)" in out
    assert "Main agent, all estimates together: about 1 min 19 s of 25 min 58 s." in out
    assert "GIT_TOKEN" not in out


def test_json_masks_and_no_text_hides(path, capsys):
    main([str(path), "--json"])
    out = capsys.readouterr().out
    assert "abc123example" not in out and "GIT_TOKEN=[hidden] git push origin rounding" in out
    main([str(path), "--json", "--no-text"])
    out = capsys.readouterr().out
    assert json.loads(out)["parts_ms"] == PARTS
    for word in ("GIT_TOKEN", "pytest", "money", "invoices", "gh run", "/work", "example"):
        assert word not in out


def test_shipped_example_is_current(tmp_path):
    ours = Path(__file__).parent.parent / "examples"
    write_example(tmp_path)
    for f in ("example.jsonl", "example/subagents/agent-a1.jsonl", "example/subagents/agent-a1.meta.json"):
        assert (ours / f).read_text(encoding="utf-8") == (tmp_path / f).read_text(encoding="utf-8")


def test_summary_of_a_folder(path, capsys, tmp_path):
    (tmp_path / "empty.jsonl").write_text("{}\n", encoding="utf-8")
    second = write_example(tmp_path / "second")
    for f in (second, second.parent / "example" / "subagents" / "agent-a1.jsonl"):  # another session, not a copy
        f.write_text(f.read_text(encoding="utf-8").replace('"uuid": "', '"uuid": "z'), encoding="utf-8")
    assert main([str(tmp_path), "--json"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["total_ms"] == 2 * 1_557_800 and d["unreadable"] == 1 and len(d["sessions"]) == 2
    assert d["parts_ms"]["test"] == 320_000
    assert d["findings"][0] | {"fix": ""} == {"sort": "same command again", "findings": 2, "sessions": 2, "saved_ms": 80_000, "fix": ""}
    main([str(tmp_path)])
    out = capsys.readouterr().out
    assert out.startswith("2 sessions.") and "same command again: 2 in 2 sessions, about 1 min 20 s" in out
