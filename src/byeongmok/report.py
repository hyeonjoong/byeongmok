"""Turn a session into plain data, and plain data into text."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from .find import find
from .mask import mask
from .read import read_session
from .split import IDLE_AFTER, PARTS, Lane, guessed, run_ms, split, waited


def shares(parts: dict[str, int], unit: int) -> dict[str, int]:
    """Round to a unit so that the rounded numbers still add up to the rounded total."""
    total = sum(parts.values())
    low = {k: v // unit for k, v in parts.items()}
    left = (total + unit // 2) // unit - sum(low.values())
    for k in sorted(parts, key=lambda k: parts[k] % unit, reverse=True)[: max(left, 0)]:
        low[k] += 1
    return {k: v * unit for k, v in low.items()}


def clock(ms: int, unit: int = 1000) -> str:
    if unit < 1000:
        return f"{ms / 1000:.1f} s"
    s = round(ms / 1000)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s // 3600:,} h {s % 3600 // 60:02d} min {s % 60:02d} s"


def unit_for(total: int) -> int:
    return 100 if total < 60_000 else 1000


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _notes(main: Lane, subs: list[Lane], skipped: int) -> list[str]:
    lanes = [main, *subs]
    calls = [c for lane in lanes for c in lane.agent.calls]
    out = []
    mixed = sum(1 for lane in lanes for o in lane.owned.values() if "mixed" in o)
    if mixed:
        out.append(f"{mixed} approved call(s) have no record of when they started, so permission and run are shown together.")
    guesses = sum(guessed(c) for c in calls)
    if guesses:
        out.append(f"{guesses} edit(s) took 3 s or more and no record says why. That time is counted as waiting for permission. A hook could be the reason too.")
    unclear = main.parts().get("unclear", 0)
    if unclear >= 1000:
        out.append(f"{clock(unclear)} is unclear: no record explains it. Hooks, a queue, or a computer that slept can be behind it.")
    cut = sum(c.unfinished for c in calls)
    if cut:
        out.append(f"{cut} call(s) have no result. They are counted until the interruption, the next message or the end of the file.")
    bad = sum(lane.agent.bad_lines for lane in lanes)
    if bad:
        out.append(f"{bad} line(s) could not be read or have no time, and were left out.")
    back = sum(lane.agent.backwards for lane in lanes)
    if back:
        out.append(f"{back} record(s) are more than a minute older than a record written before them, as after a changed clock. They were sorted by time, and the parts around them may be wrong.")
    if main.agent.inline_sidechain:
        out.append(f"{main.agent.inline_sidechain} subagent record(s) are inside the main file, as older versions wrote them. They were left out.")
    if skipped:
        out.append(f"{skipped} subagent file(s) had no usable messages and were left out.")
    return out


def session(path: Path, text: bool = True, idle_after: int = IDLE_AFTER, done: set[str] | None = None) -> dict:
    """Everything the outputs need. With text=False no command, path, name or description is in it. For done see read.py."""
    agent, sub_agents, skipped = read_session(path, done)
    subs = [split(a, idle_after=idle_after, sub=True) for a in sub_agents]
    main = split(agent, subs, idle_after)
    zero = agent.start
    unit = unit_for(main.total)

    def lane(x: Lane, name: str) -> dict:
        calls = {c.id: c for c in x.agent.calls}
        slices = []
        for s in x.slices:
            c = calls.get(s.owner)
            slices.append({"start_ms": s.start - zero, "ms": s.ms, "part": s.part, "call": c.id if c else None})
        listed = []
        for c in x.agent.calls:
            row = {"id": c.id, "tool": mask(c.name) if text or not c.name.startswith("mcp__") else "mcp", "part": c.kind, "start_ms": c.asked - zero, "ms": c.end - c.asked, "wait_ms": waited(c)}
            row |= {"charged_ms": run_ms(x, c), "permission": c.permission, "failed": c.failed, "result_chars": len(c.result)}
            if text:
                row["text"] = mask(c.text)
            listed.append(row)
        return {"name": name, "start_ms": x.agent.start - zero, "total_ms": x.total, "parts_ms": x.parts(), "slices": slices, "calls": listed}

    names = [f"subagent {i}" + (f": {mask(a.name, 60)}" if text and a.name else "") for i, a in enumerate(sub_agents, 1)]
    found = find(main, "main agent")
    for x, n in zip(subs, names, strict=True):
        found += find(x, n, main=False)
    found.sort(key=lambda f: (not f.main, -(f.saved or 0)))
    findings = []
    for f in found:
        row = {"sort": f.sort, "title": f.title, "agent": f.agent, "saves_session_time": f.main, "saved_ms": f.saved, "why": f.why, "fix": f.fix, "calls": [c.id for c in f.calls]}
        if text:
            row["title"], row["why"] = mask(f.title, 200), mask(f.why, 1000)
            row["examples"] = list(dict.fromkeys(mask(c.text, 100) for c in f.calls if c.text))[:3]
        elif f.sort == "permission":
            row["title"] = f.title.split(": ", 1)[0]
            row["why"] = f.why.replace(f"times for {f.title.split(': ', 1)[1]}.", "times for one kind of call.", 1)
        findings.append(row)
    return {
        "session": path.stem if text else "session",
        "start": iso(zero),
        "total_ms": main.total,
        "parts_ms": main.parts(),
        "shown_ms": shares(main.parts(), unit),
        "unit_ms": unit,
        "saved_ms": sum(f.saved or 0 for f in found if f.main),
        "main": lane(main, "main agent"),
        "subagents": [lane(x, n) for x, n in zip(subs, names, strict=True)],
        "findings": findings,
        "notes": _notes(main, subs, skipped),
        "copied_records": agent.copied,
    }


def part_lines(shown: dict[str, int], unit: int) -> list[str]:
    total = sum(shown.values())
    busy = total - shown.get("idle", 0)
    rows = [(PARTS[k][1], clock(v, unit), f"{100 * v / total if total else 0:5.1f}%", "" if k == "idle" else f"{100 * v / busy if busy else 0:5.1f}%") for k, v in sorted(shown.items(), key=lambda x: -x[1])]
    rows.append(("total", clock(total, unit), "100.0%", "100.0%"))
    wide = max(len(r[1]) for r in rows)
    if busy == total:
        return [f"  {n:<40} {t:>{wide}}  {p:>6}" for n, t, p, _ in rows]
    head = f"  {'':<40} {'':>{wide}}  of all  without idle"
    return [head, *(f"  {n:<40} {t:>{wide}}  {p:>6}  {q:>12}".rstrip() for n, t, p, q in rows)]


def session_text(d: dict, limit: int = 8) -> str:
    unit = d["unit_ms"]
    out = [f"Session {d['session']}, started {d['start']}", "", "Where the time went", *part_lines(d["shown_ms"], unit)]
    if d["subagents"]:
        out += ["", "Subagents (they run beside the main agent, so this is not added to the total)"]
        for s in d["subagents"][:limit]:
            work = {k: v for k, v in s["parts_ms"].items() if k != "idle"}
            top = ", ".join(f"{PARTS[k][1].split(': ')[-1]} {clock(v, unit_for(sum(work.values())))}" for k, v in sorted(work.items(), key=lambda x: -x[1])[:3])
            out.append(f"  {s['name']}: {clock(sum(work.values()), unit_for(sum(work.values())))} ({top})")
        if len(d["subagents"]) > limit:
            out.append(f"  and {len(d['subagents']) - limit} more, all in --json and --html")
    out += ["", "What to fix"]
    if not d["findings"]:
        out.append("  Nothing found by the checks this tool has.")
    for i, f in enumerate(d["findings"][:limit], 1):
        saved = "time not known" if f["saved_ms"] is None else f"about {clock(f['saved_ms'], unit_for(f['saved_ms']))}"
        where = "" if f["saves_session_time"] else f", in {f['agent']}, which may not shorten the session"
        out += [f"  {i}. {f['title']} ({saved}{where})", f"     Why: {f['why']}", f"     Fix: {f['fix']}"]
        out += [f"     e.g. {e}" for e in f.get("examples", [])[:2]]
    if len(d["findings"]) > limit:
        out.append(f"  and {len(d['findings']) - limit} more, all in --json and --html")
    if d["saved_ms"]:
        out += ["", f"Main agent, all estimates together: about {clock(d['saved_ms'], unit_for(d['saved_ms']))} of {clock(sum(d['shown_ms'].values()), unit)}."]
    if d["notes"]:
        out += ["", "Notes", *(f"  - {n}" for n in d["notes"])]
    return "\n".join(out)


def summary(sessions: list[dict], unreadable: int = 0) -> dict:
    parts: dict[str, int] = {}
    sorts: dict[str, dict] = {}
    for d in sessions:
        for k, v in d["parts_ms"].items():
            parts[k] = parts.get(k, 0) + v
        for f in d["findings"]:
            if f["saves_session_time"]:
                s = sorts.setdefault(f["sort"], {"sort": f["sort"], "findings": 0, "sessions": set(), "saved_ms": 0, "fix": f["fix"]})
                s["findings"] += 1
                s["sessions"].add(id(d))
                s["saved_ms"] += f["saved_ms"] or 0
    parts = {k: parts[k] for k in PARTS if k in parts}
    total = sum(parts.values())
    return {
        "sessions": [{k: d[k] for k in ("session", "start", "total_ms", "parts_ms", "saved_ms")} for d in sessions],
        "unreadable": unreadable,
        "copied_records": sum(d["copied_records"] for d in sessions),
        "total_ms": total,
        "parts_ms": parts,
        "shown_ms": shares(parts, unit_for(total)),
        "unit_ms": unit_for(total),
        "findings": sorted(({**s, "sessions": len(s["sessions"])} for s in sorts.values()), key=lambda s: -s["saved_ms"]),
    }


def summary_text(d: dict) -> str:
    n = len(d["sessions"])
    out = [f"{n} session{'s' if n != 1 else ''}. Sessions can run at the same time, so this is session time and not clock time.", "", "Where the time went", *part_lines(d["shown_ms"], d["unit_ms"]), "", "What to fix"]
    for s in d["findings"]:
        saved = f"about {clock(s['saved_ms'], unit_for(s['saved_ms']))}" if s["saved_ms"] else "time not known"
        out += [f"  {s['sort']}: {s['findings']} in {s['sessions']} session{'s' if s['sessions'] != 1 else ''}, {saved}", f"     Fix: {s['fix']}"]
    if not d["findings"]:
        out.append("  Nothing found by the checks this tool has.")
    most = sorted((x for x in d["sessions"] if x["saved_ms"]), key=lambda x: -x["saved_ms"])[:5]
    if most:
        out += ["", "Sessions with the most to save"]
        out += [f"  {x['session']}  {x['start']}  about {clock(x['saved_ms'], unit_for(x['saved_ms']))}" for x in most]
    if d["copied_records"]:
        out += ["", f"{d['copied_records']:,} record(s) are copies from another of these sessions, as after a fork. They are counted once."]
    if d["unreadable"]:
        out += ["", f"{d['unreadable']} file(s) had no usable messages of their own and were left out."]
    return "\n".join(out)
