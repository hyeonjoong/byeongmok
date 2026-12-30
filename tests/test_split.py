import random

import pytest
from make import Script

from byeongmok.read import ReadError, Span
from byeongmok.report import session, shares
from byeongmok.split import sweep

ASKED = {"permissionDecision": {"decision": "accept", "source": "user_temporary"}}


def parts(tmp_path, s: Script, **kw) -> dict:
    return session(s.write(tmp_path / "a.jsonl"), **kw)["parts_ms"]


def test_parallel_calls_are_charged_once_to_the_one_that_ends_last(tmp_path):
    s = Script().person(0, "go")
    s.call(2, "m", "a", "Bash", command="pytest a.py").call(3, "m", "b", "WebFetch", url="https://example.org")
    s.result(8, "a").result(12, "b").say(13, "n")
    # 0-2 and 2-3 model (a already runs at 2-3, but the model was still writing), 3-12 web, 12-13 model
    assert parts(tmp_path, s) == {"write": 4_000, "web": 9_000}


def test_short_call_beside_a_long_one_costs_nothing(tmp_path):
    s = Script().person(0, "go").call(1, "m", "a", "Bash", command="make all").call(1, "m", "b", "Read", file_path="/x/a.py")
    s.result(3, "b").result(11, "a").say(12, "n")
    d = session(s.write(tmp_path / "a.jsonl"))
    assert d["parts_ms"] == {"write": 2_000, "build": 10_000}
    assert [(c["tool"], c["ms"], c["charged_ms"]) for c in d["main"]["calls"]] == [("Bash", 10_000, 10_000), ("Read", 2_000, 0)]


@pytest.mark.parametrize(
    ("name", "given", "more", "want"),
    [
        ("Bash", {"command": "ls"}, ASKED, {"mixed": 30_000}),
        ("Edit", {"file_path": "/x"}, ASKED, {"permission": 30_000}),
        ("Edit", {"file_path": "/x"}, {}, {"permission": 30_000}),
        ("Bash", {"command": "ls"}, {}, {"shell": 30_000}),
        ("Bash", {"command": "ls"}, {"toolDenialKind": "user-rejected"}, {"permission": 30_000}),
        ("AskUserQuestion", {}, {}, {"reply": 30_000}),
        ("WebFetch", {"url": "u"}, {**ASKED, "toolUseResult": {"durationMs": 4_000}}, {"permission": 26_000, "web": 4_000}),
        ("WebSearch", {"query": "u"}, {"toolUseResult": {"durationSeconds": 4.5}}, {"unclear": 25_500, "web": 4_500}),
        ("mcp__x__y", {}, {}, {"mcp": 30_000}),
        ("Agent", {}, {"toolUseResult": {"status": "completed"}}, {"subagents": 30_000}),
    ],
)
def test_waiting_and_running(tmp_path, name, given, more, want):
    s = Script().person(0, "go").call(1, "m", "a", name, **given).result(31, "a", **more).say(32, "n")
    assert parts(tmp_path, s) == {"write": 2_000, **want}


def test_time_without_a_sign_of_life_is_unclear(tmp_path):
    s = Script().person(0, "go").call(1, "m", "a", "Bash", command="ls").result(1002, "a").say(3000, "n")
    assert parts(tmp_path, s) == {"write": 1_000, "unclear": 1_001_000 + 1_998_000}


def test_gap_limit_and_interruption(tmp_path):
    s = Script().person(0, "go").say(1, "m").person(301, "a").person(311, "[Request interrupted by user]").person(612, "b").say(613, "n")
    # 300 s is not longer than five minutes, 301 s is
    assert parts(tmp_path, s) == {"write": 2_000, "reply": 300_000, "think": 10_000, "idle": 301_000}
    assert parts(tmp_path, s, idle_after=60_000) == {"write": 2_000, "think": 10_000, "idle": 601_000}


def test_background_command(tmp_path):
    s = Script().person(0, "go").call(1, "m", "a", "Bash", command="make all", run_in_background=True).result(1.5, "a", toolUseResult={"backgroundTaskId": "t7"})
    s.say(2, "n").person(902, "<task-notification><task-id>t7</task-id></task-notification>").say(903, "o")
    assert parts(tmp_path, s) == {"write": 1_000 + 500 + 1_000, "build": 500, "background": 900_000}


def test_compaction_and_request_record(tmp_path):
    s = Script().person(0, "go").row(3, "api-request", querySource="sdk").say(5, "m")
    s.row(9, "system", subtype="compact_boundary", compactMetadata={"trigger": "auto", "durationMs": 4_000}).say(10, "n")
    # nothing says what happened in the 3 s before the request was sent
    assert parts(tmp_path, s) == {"unclear": 3_000, "write": 3_000, "compact": 4_000}


def test_call_without_result_is_said(tmp_path):
    s = Script().person(0, "go").call(1, "m", "a", "Bash", command="ls").say(5, "n")
    d = session(s.write(tmp_path / "a.jsonl"))
    assert d["total_ms"] == 5_000 and "1 call(s) have no result" in d["notes"][0]


def test_rows_out_of_order_copies_and_broken_lines(tmp_path):
    s = Script().person(0, "go").call(1, "m", "a", "Read", file_path="/x").result(3, "a").say(4, "n")
    s.rows[1], s.rows[2] = s.rows[2], s.rows[1]
    s.rows.append(s.rows[0])
    p = s.write(tmp_path / "a.jsonl")
    p.write_text(p.read_text(encoding="utf-8") + '{"type": "user", "timest', encoding="utf-8")
    d = session(p)
    assert d["parts_ms"] == {"write": 2_000, "read": 2_000}
    assert d["notes"] == ["1 line(s) could not be read or have no time, and were left out."]


def test_nothing_to_measure(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text('{"type": "mode"}\n[]\n7\n', encoding="utf-8")
    with pytest.raises(ReadError, match="nothing to measure"):
        session(p)


def brute(start, end, spans):
    """The rule of split.py written as plainly as possible, one millisecond at a time."""
    out = {}
    for t in range(start, end):
        here = [(o, -min(s.end, end), -i, s) for i, (o, s) in enumerate(spans) if s.start <= t < s.end]
        k = min(here, key=lambda x: x[:3])[3] if here else Span(0, 0, "unclear")
        out[k.what, k.owner] = out.get((k.what, k.owner), 0) + 1
    return out


@pytest.mark.parametrize("seed", range(150))
def test_sweep_equals_the_plain_rule(seed):
    r = random.Random(seed)
    spans = [(r.randrange(4), Span(a := r.randrange(-10, 110), a + r.randrange(0, 60), r.choice("xyz"), r.choice("123"))) for _ in range(r.randrange(12))]
    slices = sweep(0, 100, spans)
    got = {}
    for s in slices:
        got[s.part, s.owner] = got.get((s.part, s.owner), 0) + s.ms
    assert got == brute(0, 100, spans)
    assert slices[0].start == 0 and slices[-1].end == 100
    assert all(a.end == b.start and a.ms > 0 for a, b in zip(slices, slices[1:], strict=False))


def chaos(r: random.Random, sub: bool) -> Script:
    """A session with everything in any order, also things that make no sense."""
    s, at, ids = Script(sub), 0.0, []
    s.person(0, "go")
    for i in range(r.randrange(1, 40)):
        at += r.choice([0, 0.001, 0.3, 2, 40, 400, 5000]) * r.random()
        k = r.randrange(9)
        if k <= 2:
            name = r.choice(["Bash", "Read", "Edit", "Agent", "AskUserQuestion", "WebSearch", "mcp__a__b"])
            s.call(at, f"m{r.randrange(i + 1)}", f"c{i}", name, command=r.choice(["pytest", "sleep 30", "ls", "git push x"]), file_path="/w/a.py")
            ids.append(f"c{i}")
        elif k <= 4 and ids:
            more = r.choice([{}, ASKED, {"toolUseResult": {"durationMs": r.randrange(10**6)}}, {"toolUseResult": {"backgroundTaskId": "t"}}, {"toolDenialKind": "user-rejected"}])
            s.result(at, r.choice(ids), "same", **more)
        elif k == 5:
            s.row(at, "system", subtype=r.choice(["api_error", "compact_boundary"]), retryInMs=r.randrange(9**6), compactMetadata={"durationMs": r.randrange(9**6), "trigger": "manual"})
        elif k == 6 and ids:
            s.row(at, "call-started", toolUseId=r.choice(ids))
        elif k == 7:
            s.person(at, r.choice(["next", "[Request interrupted by user]", "<task-notification><task-id>t</task-id>"]))
        else:
            s.think(at, f"m{r.randrange(i + 1)}")
    if r.random() < 0.2:
        r.shuffle(s.rows)
    return s


@pytest.mark.parametrize("seed", range(150))
def test_parts_always_add_up(tmp_path, seed):
    r = random.Random(seed)
    p = chaos(r, False).write(tmp_path / "a.jsonl")
    for i in range(r.randrange(3)):
        chaos(r, True).write(tmp_path / "a" / "subagents" / f"agent-{i}.jsonl")
    d = session(p)
    for lane in (d["main"], *d["subagents"]):
        assert sum(lane["parts_ms"].values()) == lane["total_ms"] == sum(s["ms"] for s in lane["slices"])
    assert sum(d["shown_ms"].values()) == (d["total_ms"] + d["unit_ms"] // 2) // d["unit_ms"] * d["unit_ms"]
    assert 0 <= d["saved_ms"] <= d["total_ms"] - d["parts_ms"].get("idle", 0)
    assert all(0 <= c["charged_ms"] <= c["ms"] for c in d["main"]["calls"])


def test_rounded_numbers_add_up():
    assert shares({"a": 1_400, "b": 1_400, "c": 1_400}, 1000) == {"a": 2_000, "b": 1_000, "c": 1_000}  # 4.2 s is shown as 4 s


DAY = 86_400


@pytest.mark.parametrize("started", [False, True])
@pytest.mark.parametrize("name", ["Bash", "Agent"])
def test_killed_during_a_call_and_resumed_after_three_days(tmp_path, name, started):
    s = Script().person(0, "go").call(2, "m", "a", name, command="cargo build")
    if started:
        s.row(2, "call-started", toolUseId="a")
    t = 3 * DAY
    s.person(t, "continue").call(t + 2, "n", "b", "Bash", command="pytest").result(t + 22, "b").say(t + 24, "o")
    # model 0-2, t to t+2, t+22 to t+24. The dead call must not swallow the tests or the three days.
    assert parts(tmp_path, s) == {"write": 6_000, "test": 20_000, "idle": (t - 2) * 1000}


def test_call_without_result_ends_when_the_model_goes_on(tmp_path):
    s = Script().person(0, "go").call(2, "m", "a", "Bash", command="cargo build").say(5, "n").person(15, "x").say(16, "o")
    assert parts(tmp_path, s) == {"write": 6_000, "reply": 10_000}


def test_message_during_a_running_call_does_not_end_it(tmp_path):
    s = Script().person(0, "go").call(2, "m", "a", "Bash", command="cargo build").person(10, "also this").result(32, "a").say(33, "n")
    d = session(s.write(tmp_path / "a.jsonl"))
    assert d["parts_ms"] == {"write": 3_000, "build": 30_000} and d["notes"] == []


def test_pause_before_a_slash_command_and_before_a_hook_record(tmp_path):
    s = Script().person(0, "go").say(1, "m").person(31, "caveat", isMeta=True).person(31.1, "/model").say(32, "n")
    assert parts(tmp_path, s) == {"write": 1_900, "reply": 30_100}
    s = Script().person(0, "go").say(1, "m").person(9, "Stop hook feedback", isMeta=True).say(10, "n")
    assert parts(tmp_path, s) == {"write": 2_000, "unclear": 8_000}


def test_clock_set_back_and_times_that_are_missing_or_absurd(tmp_path):
    s = Script().person(3600, "go").say(3602, "m").person(10, "x").say(12, "n")
    d = session(s.write(tmp_path / "a.jsonl"))
    assert d["total_ms"] == 3_592_000 and d["notes"][-1].startswith("2 record(s) are more than a minute older")
    s = Script().person(0, "go").say(2, "m").say(3, "n").say(4, "o")
    del s.rows[2]["timestamp"]
    s.rows[3]["timestamp"] = "0001-01-01T00:00:00+14:00"
    d = session(s.write(tmp_path / "a.jsonl"))
    assert d["total_ms"] == 2_000 and d["notes"] == ["2 line(s) could not be read or have no time, and were left out."]


def test_strange_json_is_left_out(tmp_path):
    s = Script().person(0, "go").say(2, "m")
    s.rows[1]["uuid"] = ["x"]
    p = s.write(tmp_path / "a.jsonl")
    p.write_text("[" * 200_000 + "\n" + p.read_text(encoding="utf-8"), encoding="utf-8")
    assert session(p)["total_ms"] == 2_000
