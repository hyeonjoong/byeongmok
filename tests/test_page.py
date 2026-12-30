import json
import re

from make import Script, write_example

from byeongmok.cli import main
from byeongmok.page import Axis, page, tick
from byeongmok.report import session


def test_page_numbers_and_safety(tmp_path, capsys):
    out = tmp_path / "t.html"
    assert main([str(write_example(tmp_path)), "--html", str(out)]) == 0
    html = out.read_text(encoding="utf-8")
    assert "Total 25 min 58 s. Estimated savings in the main agent: about 1 min 19 s." in html
    assert "tool: tests</th><td>2 min 40 s</td><td>10.3%</td>" in html
    assert "default-src 'none'" in html and "@@" not in html
    assert not re.search(r"https?://|\bsrc=|@import|url\(", html)
    lanes = json.loads(re.search(r'type="application/json">(.*?)</script>', html, re.S)[1])
    assert [x["name"] for x in lanes] == ["Charged to", "Main agent", "Tools", "Person", "subagent 1: Check the invoices"]
    push = next(b for b in lanes[2]["blocks"] if "git push" in b[4])
    assert push[:2] == [208_600, 3_000]  # drawn from its start, without the 20 s of waiting


def test_text_from_a_session_cannot_become_markup(tmp_path):
    bad = "</script><script>alert(1)</script>@@DATA@@"
    s = Script().person(0, "go").call(1, "m", "a", "Bash", command=f"echo '{bad}'; sleep 40").result(50, "a").say(51, "n")
    html = page(session(s.write(tmp_path / "a.jsonl")))
    assert "alert(1)</script>" not in html and "&lt;script&gt;alert(1)" in html
    assert html.count("<script") == 2


def test_axis_cuts_idle_time():
    a = Axis(1_100_000, [(50_000, 1_050_000)])  # 100 s of work around 1000 s of nothing, which is drawn as 2 s
    assert [round(a(t), 4) for t in (0, 50_000, 1_050_000, 1_100_000)] == [0, 0.4902, 0.5098, 1]
    assert tick(3_725_000) == "1:02:05"


def test_messages_when_something_is_wrong(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "none"))
    assert main([]) == 2 and "No Claude Code session was found" in capsys.readouterr().err
    assert main([str(tmp_path / "x.jsonl")]) == 2 and "does not exist" in capsys.readouterr().err
    assert main([str(tmp_path)]) == 2 and "no session files" in capsys.readouterr().err
    p = write_example(tmp_path)
    before = p.read_bytes()
    assert main([str(p), "--html", str(p)]) == 2 and "overwrite" in capsys.readouterr().err
    assert p.read_bytes() == before
    assert main([str(tmp_path), "--html", "x.html"]) == 2 and "one session" in capsys.readouterr().err


def test_newest_session_of_the_current_folder(tmp_path, capsys, monkeypatch):
    work = tmp_path / "my shop"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    write_example(tmp_path / "config" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(work.resolve())))
    assert main([]) == 0
    assert "25 min 58 s" in capsys.readouterr().out


def test_page_never_replaces_another_file(tmp_path, capsys):
    p, mine = write_example(tmp_path), tmp_path / "mine.html"
    mine.write_text("<!doctype html><p>my own page", encoding="utf-8")
    other = tmp_path / "other.jsonl"
    other.write_bytes(p.read_bytes())
    for target in (mine, other):
        before = target.read_bytes()
        assert main([str(p), "--html", str(target)]) == 2 and "will not overwrite" in capsys.readouterr().err
        assert target.read_bytes() == before
    page_file = tmp_path / "page.html"
    assert main([str(p), "--html", str(page_file)]) == main([str(p), "--html", str(page_file)]) == 0


def test_broken_characters_and_a_file_given_twice(tmp_path, capsys):
    s = Script().person(0, "go").call(1, "m", "a", "\ud800x").result(2, "a").say(3, "n")
    p = tmp_path / "a.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in s.rows), encoding="utf-8")
    assert main([str(p), "--html", str(tmp_path / "a.html")]) == 0
    capsys.readouterr()
    assert main([str(p), str(p), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["total_ms"] == 3_000
