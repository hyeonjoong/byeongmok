import time

import pytest
from make import Script

from byeongmok import shell
from byeongmok.mask import mask
from byeongmok.report import session

ASKED = {"permissionDecision": {"decision": "accept", "source": "user_temporary"}}


def found(tmp_path, s: Script) -> dict:
    return {f["sort"]: f for f in session(s.write(tmp_path / "a.jsonl"))["findings"]}


def reads(first="Look at src/one.py and src/two.py", result="x = 1", second="/w/src/two.py", between=None) -> Script:
    s = Script().person(0, first).call(4, "m1", "a", "Read", file_path="/w/src/one.py").result(6, "a", result)
    if between:
        s.person(6.5, between)
    return s.call(10, "m2", "b", "Read", file_path=second).result(13, "b").say(14, "m3")


def test_independent_reads(tmp_path):
    f = found(tmp_path, reads())["one after another"]
    # reads of 2 and 3 s side by side save 2 s, and one turn of 4 s is not needed
    assert f["saved_ms"] == 6_000
    assert "(3.0 s instead of 5.0 s)" in f["why"]


@pytest.mark.parametrize(
    "s",
    [
        reads(first="Look at src/one.py"),  # the second path was not known yet
        reads(result="from two import x  # see src/two.py"),  # the first result led to the second
        reads(second="/w/src/one.py"),  # the same file again
        reads(between="now src/two.py please"),  # the person asked for it in between
    ],
)
def test_reads_that_may_depend_are_left_alone(tmp_path, s):
    assert "one after another" not in found(tmp_path, s)


def repeat(command="cargo build", edit=False, second="ok") -> Script:
    s = Script().person(0, "go").call(1, "m1", "a", "Bash", command=command).result(21, "a", "ok")
    if edit:
        s.call(22, "m2", "e", "Edit", file_path="/w/a.rs").result(22.1, "e")
    return s.call(23, "m3", "b", "Bash", command=command).result(43, "b", second).say(44, "m4")


def test_many_look_ups_in_a_row_are_quick(tmp_path):
    n = 3000
    s = Script().person(0, "Read " + " ".join(f"src/file{i}.py" for i in range(n)))
    for i in range(n):
        s.call(2 * i + 1, f"m{i}", f"c{i}", "Read", file_path=f"/w/src/file{i}.py").result(2 * i + 1.5, f"c{i}", "x = 1\n" * 50)
    p = s.write(tmp_path / "a.jsonl")
    start = time.process_time()
    (f,) = session(p)["findings"]
    assert time.process_time() - start < 6  # 1 s where 0.1.0 needed 9 s
    # all reads but one, 0.5 s each, and a turn of 1.5 s for each message but the first
    assert f["saved_ms"] == (n - 1) * 500 + (n - 1) * 1500 and f["title"].startswith("3000 independent")


def test_repeated_command(tmp_path):
    assert found(tmp_path, repeat())["same command again"]["saved_ms"] == 20_000
    assert "same command again" not in found(tmp_path, repeat(edit=True))
    assert "same command again" not in found(tmp_path, repeat(second="other"))


def test_repeat_beside_something_longer_saves_nothing(tmp_path):
    s = Script().person(0, "go").call(1, "m1", "a", "Bash", command="cargo build").result(21, "a", "ok")
    s.call(23, "m3", "b", "Bash", command="cargo build").call(23, "m3", "c", "Bash", command="cargo doc").result(43, "b", "ok").result(60, "c").say(61, "m4")
    assert found(tmp_path, s) == {}


def test_permission(tmp_path):
    s = Script().person(0, "go")
    for i, wait in enumerate((10, 20, 900)):
        at = 1000 * i + 1
        s.call(at, f"m{i}", f"c{i}", "Bash", command=f"git push origin b{i}").row(at + wait, "call-started", toolUseId=f"c{i}").result(at + wait + 1, f"c{i}", **ASKED)
    d = session(s.write(tmp_path / "a.jsonl"))
    assert d["parts_ms"]["permission"] == 930_000
    (f,) = d["findings"]
    assert f["title"] == "3 permission questions of the same kind: git push"
    assert f["saved_ms"] == 20_000 + 300_000  # not the first one, and of the long one five minutes


def test_no_text_hides_the_kind_of_command(tmp_path):
    s = Script().person(0, "go")
    for i in (0, 40):
        s.call(i + 1, f"m{i}", f"c{i}", "Bash", command="was --x").row(i + 20, "call-started", toolUseId=f"c{i}").result(i + 21, f"c{i}", **ASKED)
    (f,) = session(s.write(tmp_path / "a.jsonl"), text=False)["findings"]
    assert f["title"] == "2 permission questions of the same kind" and "Permission was asked 2 times for one kind of call." in f["why"]


def test_permission_that_cannot_be_measured(tmp_path):
    s = Script().person(0, "go").call(1, "m", "a", "Bash", command="git push a").result(9, "a", **ASKED).call(10, "n", "b", "Bash", command="git push b").result(19, "b", **ASKED)
    f = found(tmp_path, s)["permission"]
    assert f["saved_ms"] is None and "count as 0" in f["why"]


def test_large_output_claims_no_time(tmp_path):
    s = Script().person(0, "go").call(1, "m", "a", "Bash", command="cat log").result(2, "a", "x" * 50_000).say(3, "n")
    f = found(tmp_path, s)["large output"]
    assert f["saved_ms"] is None and "50,000 together" in f["why"]


@pytest.mark.parametrize(
    ("line", "kind", "full"),
    [
        ("pytest", "test", True),
        ("cd /w && uv run pytest -q -n 3 2>&1 | tail -5", "test", True),
        ("python3 -m pytest tests/ --tb short", "test", True),
        ("pytest tests/test_a.py", "test", False),
        ("pytest -k money", "test", False),
        ("CI=1 npm test", "test", True),
        ("npm test -- money", "test", False),
        ("go test ./...", "test", True),
        ("go test ./money", "test", False),
        ("cargo test", "test", True),
        ("npx jest --testNamePattern=x", "test", False),
        ("cat pytest.ini", "shell", False),
        ("ls test", "shell", False),
        ("git commit -m 'run pytest; sleep 50'", "shell", False),
        ("cat > a.sh <<'E'\npytest\nE", "shell", False),
        ("pip install -e .", "install", False),
        ("npm run build", "build", False),
        ("sleep 30; gh run view", "sleep", False),
        ("cat > t.py <<'E'\nsleep 50\nE\npytest", "test", True),
        ("cat <<-E | pytest\nx\n\tE", "test", True),
        ('git commit -m "$(cat <<\'EOF\'\nit\'s\nEOF\n)" && pytest', "test", True),
        ("grep a <<< b; pytest", "test", True),
        ("cd /w\nsleep 40", "sleep", False),
        ("cat > a <<E\npip install x", "shell", False),
        ("makeinfo a.texi", "shell", False),
        ("make-thing", "shell", False),
        ("make -j 4", "build", False),
        ("cargo test -p money", "test", False),
        ("pytest -p no:cacheprovider", "test", True),
        ("until test -f x; do sleep 5; done", "shell", False),
    ],
)
def test_shell(line, kind, full):
    assert (shell.kind(line), shell.full_test(line)) == (kind, full)


def test_sleeps_and_family():
    assert shell.sleeps("sleep 2m && sleep 5") == 125
    assert shell.sleeps("while true; do sleep 9; done") == 0
    assert shell.family("cd x && git push origin main") == "git push"
    assert shell.family("/usr/bin/python3 a.py") == "python3"


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("API_KEY=abc123 run", "API_KEY=[hidden] run"),
        ("curl -H 'Authorization: Bearer abcdef123456' x", None),
        ("export DB_PASSWORD='two words here'", "export DB_PASSWORD=[hidden]"),
        ("tool --password hunter22 --all", "tool --password [hidden] --all"),
        ("git clone https://me:pw12@host/x", "git clone https://[hidden]@host/x"),
        ("curl -u me:pw12 host", "curl -u [hidden] host"),
        ("echo gh" + "p_abcdefghijklmnop1234", "echo [hidden]"),
        ("cat /Users/someone/a.txt /home/other/b", "cat ~/a.txt ~/b"),
        ("git log --author x", "git log --author x"),
    ],
)
def test_mask(text, want):
    out = mask(text)
    if want:
        assert out == want
    for secret in ("abc123", "abcdef123456", "two words", "hunter22", "pw12", "ghp_", "someone"):
        assert secret not in out


def test_line_that_sleeps_and_tests_is_counted_once(tmp_path):
    s = Script().person(0, "go")
    for i in range(4):
        s.call(64 * i + 1, f"m{i}", f"c{i}", "Bash", command="sleep 40 && pytest").result(64 * i + 61, f"c{i}", f"{i} failed")
        s.call(64 * i + 62, f"e{i}", f"x{i}", "Edit", file_path="/w/a.py").result(64 * i + 62.1, f"x{i}")
    # four waits, half of 40 s each, and nothing for the test runs in the same lines
    assert {k: f["saved_ms"] for k, f in found(tmp_path, s).items()} == {"sleep": 80_000}


def test_two_groups_of_repeats_are_counted_in_words_as_in_time(tmp_path):
    s = Script().person(0, "go")
    for i, text in enumerate(("ok", "ok", "other", "other")):
        s.call(30 * i + 1, f"m{i}", f"c{i}", "Bash", command="cargo build").result(30 * i + 21, f"c{i}", text)
    f = found(tmp_path, s)["same command again"]
    assert f["saved_ms"] == 40_000 and f["why"].startswith("2 times the command gave the same output as the run before it")


def test_no_output_is_not_the_same_output(tmp_path):
    s = Script().person(0, "go")
    for i in (0, 1):
        s.call(30 * i + 1, f"m{i}", f"c{i}", "Bash", command="./deploy").result(30 * i + 21, f"c{i}", "(Bash completed with no output)")
    assert found(tmp_path, s) == {}


def test_slow_edits_are_called_a_guess(tmp_path):
    s = Script().person(0, "go")
    for i in (0, 1):
        s.call(10 * i + 1, f"m{i}", f"c{i}", "Edit", file_path="/w/a.py").result(10 * i + 7, f"c{i}")
    d = session(s.write(tmp_path / "a.jsonl"))
    (f,) = d["findings"]
    assert f["title"] == "2 likely permission questions of the same kind: Edit" and f["saved_ms"] == 6_000
    assert "In 2 of them it is a guess" in f["why"] and d["notes"][0].startswith("2 edit(s) took 3 s or more and no record says why.")


def test_mask_authorization_and_escaped_json():
    assert mask('curl -H "Authorization: q1w2e3r4t5" x') == 'curl -H "Authorization: [hidden]" x'
    assert mask('curl -d "{\\"password\\": \\"hunter22\\"}" x') == 'curl -d "{\\"password\\": [hidden]}" x'
    assert mask('PASSWORD="a\\"b c" x') == "PASSWORD=[hidden] x"


def test_mask_is_quick_on_long_lines():
    start = time.process_time()
    for text in ("a-" * 10_000, "-" * 20_000, "a" * 20_000, "--token" * 2_800):
        mask(text)
    assert time.process_time() - start < 10  # it took minutes with unlimited repeats
