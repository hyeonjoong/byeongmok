from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

from . import __version__
from .page import page
from .read import ReadError
from .report import session, session_text, summary, summary_text


def projects() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home() / ".claude") / "projects"


def project_folder(folder: str) -> Path:
    """Where Claude Code keeps the sessions of a folder. It puts a dash for each UTF-16 unit that is not a letter or digit."""
    name = re.sub(r"[^A-Za-z0-9]", lambda m: "--" if ord(m[0]) > 0xFFFF else "-", unicodedata.normalize("NFC", folder))
    if len(name) <= 200:
        return projects() / name
    # A long name is cut and gets a code at its end. Two long folders with the same beginning cannot be told apart, so none is taken then.
    cut = list(projects().glob(name[:200] + "-*"))
    return cut[0] if len(cut) == 1 else projects() / name


def sessions_in(folder: Path) -> list[Path]:
    """Session files of one project folder, or of all projects below a folder. Newest first."""
    found = [f for pattern in ("*.jsonl", "*/*.jsonl") for f in folder.glob(pattern) if f.is_file() and not f.name.startswith("agent-") and f.parent.name != "subagents"]
    return sorted(found, key=lambda f: f.stat().st_mtime, reverse=True)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="byeongmok", description="Where did the time of a Claude Code session go? Splits wall time into parts that add up to the total, and shows what to fix.")
    p.add_argument("path", nargs="*", type=Path, help="a session file (.jsonl) for details, or a folder or several files for a summary. Default: the newest session of the current folder")
    p.add_argument("--html", type=Path, metavar="FILE", help="also write a timeline page (one session only)")
    p.add_argument("--json", action="store_true", help="print the numbers as JSON instead of text")
    p.add_argument("--no-text", action="store_true", help="leave out commands, paths, names and session ids")
    p.add_argument("--last", type=int, default=20, metavar="N", help="in a folder, use the N newest sessions (default 20, 0 for all)")
    p.add_argument("--idle-after", type=float, default=5, metavar="MIN", help="a pause before your next message that is longer than this counts as idle (default 5)")
    p.add_argument("--version", action="version", version=f"byeongmok {__version__}")
    a = p.parse_args(argv)
    if a.last < 0 or not 0 <= a.idle_after <= 1e6:
        p.error("--last cannot be negative, and --idle-after must be from 0 to 1,000,000")

    paths: list[Path] = a.path
    if not paths:
        paths = sessions_in(project_folder(str(Path.cwd())))[:1]
        if not paths:
            print("No Claude Code session was found for the current folder. Give a .jsonl file or a folder.", file=sys.stderr)
            return 2
    if a.html and a.html.is_file() and a.html.stat().st_size:
        with a.html.open("rb") as f:
            if b"<title>byeongmok:" not in f.read(1000):  # also catches "--html SESSION.jsonl" with the page name forgotten
                print(f"{a.html} exists and is not a page of byeongmok, so it will not overwrite it. Choose another name.", file=sys.stderr)
                return 2
    files: list[Path] = []
    many = len(paths) > 1
    for x in paths:
        if x.is_dir():
            many = True
            found = sessions_in(x)
            files += found[: a.last] if a.last else found
        elif x.is_file():
            files.append(x)
        else:
            print(f"{x} does not exist.", file=sys.stderr)
            return 2
    files = list(dict.fromkeys(files))
    if not files:
        print("There are no session files (.jsonl) in that folder.", file=sys.stderr)
        return 2
    if many and a.html:
        print("--html draws one session. Give a single .jsonl file.", file=sys.stderr)
        return 2

    ready: dict[Path, dict] = {}
    failed, problem = 0, ""
    seen: set[str] | None = set() if many else None  # a resumed or forked session can begin with a copy of the older one
    for f in sorted(files, key=lambda f: f.stat().st_mtime) if many else files:
        try:
            ready[f] = session(f, text=not a.no_text, idle_after=round(a.idle_after * 60_000), done=seen)
        except ReadError as e:
            failed, problem = failed + 1, str(e)
    done = [ready[f] for f in files if f in ready]
    if not done:
        print(problem if not many else f"None of the {failed} files has messages with a time.", file=sys.stderr)
        return 1
    out = summary(done, failed) if many else done[0]
    try:
        print(json.dumps(out, ensure_ascii=False, indent=1) if a.json else summary_text(out) if many else session_text(out), flush=True)
    except BrokenPipeError:  # the reader, such as head, has seen enough
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    if a.html:
        try:
            a.html.write_text(page(out), encoding="utf-8", errors="replace")
        except OSError as e:
            print(f"The page could not be written: {e.strerror or e}", file=sys.stderr)
            return 1
        print(f"\nTimeline written to {a.html}", file=sys.stderr)
    return 0
