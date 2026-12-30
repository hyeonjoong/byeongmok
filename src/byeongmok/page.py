"""A single page with the timeline. It loads nothing from anywhere."""

from __future__ import annotations

import json
from html import escape
from importlib.resources import files

from .report import clock, unit_for
from .split import PARTS

MAX_BLOCKS = 6000
GAP = 0.02  # an idle stretch is drawn no wider than this share of the rest


class Axis:
    """Time to position (0 to 1). Long idle stretches are cut short, or a night would squeeze the work into one line."""

    def __init__(self, total: int, idle: list[tuple[int, int]]):
        work = total - sum(b - a for a, b in idle)
        cap = max(1000, work * GAP)
        self.knots = [(0, 0.0)]
        self.cuts: list[tuple[int, int]] = []
        at, x = 0, 0.0
        for a, b in idle:
            if b - a > cap:
                x += a - at
                self.knots.append((a, x))
                x += cap
                self.knots.append((b, x))
                self.cuts.append((a, b))
                at = b
        x += total - at
        self.knots.append((total, x))
        self.width = x or 1

    def __call__(self, t: float) -> float:
        for (a, x), (b, y) in zip(self.knots, self.knots[1:], strict=False):
            if t <= b:
                return (x + (y - x) * (max(t, a) - a) / (b - a) if b > a else x) / self.width
        return 1.0

    def ticks(self) -> list[tuple[int, float]]:
        steps = [s * 1000 for s in (1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600, 7200, 14400, 43200, 86400)]
        step = next((s for s in steps if self.width / s <= 8), steps[-1])
        out: list[tuple[int, float]] = []
        for a, b in zip([0, *(c[1] for c in self.cuts)], [*(c[0] for c in self.cuts), self.knots[-1][0]], strict=True):
            t = -(-a // step) * step
            while t <= b and len(out) < 60:
                x = self(t)
                if not out or x - out[-1][1] > 0.07:
                    out.append((t, x))
                t += step
        return out


def tick(ms: int) -> str:
    s = ms // 1000
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def _rows(items: list[list]) -> list[list[list]]:
    """Put blocks that overlap on separate lines."""
    lines: list[list[list]] = []
    for it in sorted(items, key=lambda i: (i[0], -i[1])):
        for line in lines:
            if line[-1][0] + line[-1][1] <= it[0]:
                line.append(it)
                break
        else:
            lines.append([it])
    return lines


def lanes(d: dict) -> tuple[list[dict], int]:
    """Blocks are [start, length, part, title, text, charged]. Returns the lanes and how many blocks were left out."""
    main = d["main"]
    out = [{"name": "Charged to", "blocks": [[s["start_ms"], s["ms"], s["part"], PARTS[s["part"]][1], "", None] for s in main["slices"]]}]
    model = [[s["start_ms"], s["ms"], s["part"], PARTS[s["part"]][1], "", None] for s in main["slices"] if PARTS[s["part"]][0] in ("model", "api")]
    out.append({"name": "Main agent", "blocks": model})
    ran = [c for c in main["calls"] if c["part"] not in ("reply", "subagents") and c["wait_ms"] < c["ms"]]
    tools = [[c["start_ms"] + c["wait_ms"], c["ms"] - c["wait_ms"], c["part"], c["tool"], c.get("text", ""), c["charged_ms"]] for c in ran]
    for i, line in enumerate(_rows(tools)):
        out.append({"name": "Tools" if i == 0 else "", "blocks": line})
    person = [[s["start_ms"], s["ms"], s["part"], PARTS[s["part"]][1], "", None] for s in main["slices"] if PARTS[s["part"]][0] == "person"]
    out.append({"name": "Person", "blocks": person})
    for s in d["subagents"]:
        calls = {c["id"]: c for c in s["calls"]}
        blocks = []
        for x in s["slices"]:
            c = calls.get(x["call"] or "")
            if x["part"] != "idle":
                blocks.append([x["start_ms"], x["ms"], x["part"], PARTS[x["part"]][1], c.get("text", "") if c else "", None])
        out.append({"name": s["name"], "blocks": blocks})
    every = sorted((b[1] for lane in out for b in lane["blocks"]), reverse=True)
    if len(every) <= MAX_BLOCKS:
        return out, 0
    floor = every[MAX_BLOCKS]
    for lane in out:
        lane["blocks"] = [b for b in lane["blocks"] if b[1] > floor]
    return out, len(every) - sum(len(lane["blocks"]) for lane in out)


def page(d: dict) -> str:
    axis = Axis(d["main"]["total_ms"], [(s["start_ms"], s["start_ms"] + s["ms"]) for s in d["main"]["slices"] if s["part"] == "idle"])
    rows, dropped = lanes(d)
    blocks = []
    for lane in rows:
        for b in lane["blocks"]:
            x, y = axis(b[0]), axis(b[0] + b[1])
            b[2] = [PARTS[b[2]][0], PARTS[b[2]][1]]
            b += [round(x, 6), round(max(y - x, 0), 6)]
        blocks.append(lane)
    data = json.dumps(blocks, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    unit, shown = d["unit_ms"], d["shown_ms"]
    total = sum(shown.values())
    ordered = sorted(shown.items(), key=lambda x: -x[1])
    parts = "".join(
        f'<tr><th scope="row"><i class="k {PARTS[k][0]}"></i>{escape(PARTS[k][1])}</th><td>{clock(v, unit)}</td><td>{100 * v / total if total else 0:.1f}%</td>'
        f'<td class="bar"><span class="{PARTS[k][0]}" style="width:{100 * v / ordered[0][1] if ordered[0][1] else 0:.2f}%"></span></td></tr>'
        for k, v in ordered
    )
    found = "".join(
        f"<li><h3>{escape(f['title'])}</h3><p class=\"save\">{'time not known' if f['saved_ms'] is None else 'about ' + clock(f['saved_ms'], unit_for(f['saved_ms']))}"
        f"{'' if f['saves_session_time'] else ', in ' + escape(f['agent']) + ', which may not shorten the session'}</p>"
        f"<p>{escape(f['why'])}</p><p>{escape(f['fix'])}</p>{''.join(f'<code>{escape(e)}</code>' for e in f.get('examples', []))}</li>"
        for f in d["findings"]
    )
    notes = list(d["notes"])
    if axis.cuts:
        notes.append(f"{len(axis.cuts)} long idle stretch(es) are drawn shorter than they were. Hatched blocks mark them.")
    if dropped:
        notes.append(f"The {dropped:,} shortest blocks are not drawn. The numbers include them.")
    ticks = "".join(f'<span style="left:{100 * x:.3f}%">{tick(t)}</span>' for t, x in axis.ticks())
    legend = "".join(f'<li><i class="k {g}"></i>{n}</li>' for g, n in (("model", "model"), ("tool", "tools"), ("person", "person"), ("agents", "subagents and background"), ("api", "API errors"), ("idle", "idle or unclear")))
    swap = {
        "@@SESSION@@": escape(d["session"]),
        "@@START@@": escape(d["start"]),
        "@@TOTAL@@": clock(total, unit),
        "@@SAVED@@": f"about {clock(d['saved_ms'], unit_for(d['saved_ms']))}" if d["saved_ms"] else "none found",
        "@@PARTS@@": parts,
        "@@FOUND@@": found or "<li><p>Nothing found by the checks this tool has.</p></li>",
        "@@NOTES@@": f"<h2>Notes</h2><ul>{''.join(f'<li>{escape(n)}</li>' for n in notes)}</ul>" if notes else "",
        "@@TICKS@@": ticks,
        "@@LEGEND@@": legend,
        "@@DATA@@": data,
    }
    template = files("byeongmok").joinpath("page.html").read_text(encoding="utf-8")
    # One pass over the template: inserted text is never searched for placeholders.
    out = []
    for i, piece in enumerate(template.split("@@")):
        out.append(swap[f"@@{piece}@@"] if i % 2 else piece)
    return "".join(out)
