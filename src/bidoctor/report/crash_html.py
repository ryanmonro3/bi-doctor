"""Self-contained HTML page for one Blue Iris crash (no external files or scripts)."""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Any

from bidoctor.core import timefmt
from bidoctor.report.findings_html import CSS as BASE_CSS
from bidoctor.report.findings_html import _build_text

CSS = (
    BASE_CSS
    + """
.head{border-left:6px solid #c0392b;padding:.4rem 1rem;background:#fdf2f0;margin:1rem 0}
.head li{margin:.2rem 0}.chart{margin:.2rem 0 1rem}.row{display:flex;align-items:center}
.row .n{width:11rem;font-size:.85rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.row .r{width:9rem;font-size:.8rem;color:#666;text-align:right}h3{margin:1.2rem 0 .3rem;
font-size:1rem}svg{background:#fafafa;border:1px solid #eee}.ev td:first-child{white-space:nowrap}
@media (prefers-color-scheme:dark){.head{background:#2a1416}.row .r{color:#94a3b8}
svg{background:#111a2b;border-color:#334155}}
"""
)
W, H = 560, 34


def _offset(s: int) -> str:
    sign = "−" if s < 0 else "+"
    s = abs(int(s))
    return f"{sign}{s // 60}:{s % 60:02d}"


def _fmt(v: float | None, unit: str) -> str:
    if v is None:
        return "-"
    if unit == "B/s":
        return f"{v * 8 / 1e6:.2f} Mbit/s"
    return f"{v:.0f}{' ' + unit if unit else ''}" if abs(v) >= 10 else f"{v:.1f} {unit}".strip()


def _spark(points: list, lo: int, hi: int, crash: int) -> str:
    vals = [p[2] if p[2] is not None else p[1] for p in points if p[1] is not None]
    top = max(vals + [p[1] for p in points if p[1] is not None] + [0.0]) or 1.0

    def x(t: float) -> float:
        return round((t + 30 - lo) / (hi - lo) * W, 1)  # minute samples drawn mid-minute

    def y(v: float) -> float:
        return round(H - 2 - v / top * (H - 4), 1)

    mean = " ".join(f"{x(p[0])},{y(p[1])}" for p in points if p[1] is not None)
    peak = " ".join(f"{x(p[0])},{y(p[2])}" for p in points if p[2] is not None)
    cx = round((crash - lo) / (hi - lo) * W, 1)
    return (
        f"<svg width='{W}' height='{H}' viewBox='0 0 {W} {H}' role='img'>"
        f"<line x1='{cx}' y1='0' x2='{cx}' y2='{H}' stroke='#c0392b' stroke-width='2'/>"
        + (
            f"<polyline points='{peak}' fill='none' stroke='#bbb' stroke-width='1'/>"
            if peak
            else ""
        )
        + (
            f"<polyline points='{mean}' fill='none' stroke='#2e86c1' stroke-width='1.5'/>"
            if mean
            else ""
        )  # fmt: skip
        + "</svg>"
    )


def _describe(e: dict[str, Any]) -> str:
    d = e.get("data") or {}
    bits = [
        f"{k}={v}" for k, v in d.items() if k not in ("changes", "line") and v not in (None, "")
    ]
    if d.get("line"):
        bits.insert(0, str(d["line"]))
    if d.get("changes"):
        bits.append(", ".join(str(c.get("path")) for c in d["changes"][:8]))
    return "; ".join(bits)


def render(data: dict[str, Any]) -> str:
    c = data["crash"]
    ts = int(c["ts"])
    lo, hi = int(data["window"]["from"]), int(data["window"]["to"])
    when = datetime.fromtimestamp(ts)
    jb = data.get("just_before") or {}
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>Blue Iris crash {timefmt.stamp(when, seconds=True)}</title>",
        f"<style>{CSS}</style></head><body>",
        f"<h1>Blue Iris crash, {timefmt.stamp(when, seconds=True)}</h1>",
        f"<p class='meta'>Blue Iris {escape(str(c.get('version') or '?'))}"
        + (
            f", running for {int(c['uptime_s']) // 3600} h {int(c['uptime_s']) % 3600 // 60} min"
            if c.get("uptime_s") is not None
            else ""
        )  # fmt: skip
        + f". Page written by bi-doctor {escape(_build_text(data))}.</p>",
    ]
    if c.get("during_shutdown"):
        parts.append(
            "<p class='note'>This crash happened while Windows was shutting down or "
            "restarting. Such crashes are usually harmless and are not counted by the checks.</p>"
        )
    parts.append("<div class='head'><h2>Just before the crash</h2><ul>")
    parts += [f"<li>{escape(h)}</li>" for h in jb.get("headline", [])]
    parts.append("</ul></div>")
    cams = jb.get("cameras") or []
    if cams:
        parts.append(
            "<table><tr><th>Camera</th><th>Log: stream losses (30 min)</th><th>Log: last loss"
            "</th><th>Log: last reconnect</th><th>Log: failed connections</th>"
            "<th>Web API: no-signal count went up</th></tr>"
        )

        def ago(v):
            return "-" if v is None else f"{v} s before"

        for cam in cams:
            api = []
            for w in cam.get("api_no_signal") or []:
                if w.get("from_s") is None:
                    when = (
                        "around the crash" if w.get("spans_crash") else f"by {w['to_s']} s before"
                    )
                elif w.get("spans_crash"):
                    when = f"between {w['from_s']} s before and {-w['to_s']} s after"
                else:
                    when = f"between {w['from_s']} and {w['to_s']} s before"
                same = " (same as the log's loss)" if w.get("matches_log_loss") else ""
                api.append(f"+{w.get('added') or 1} {when}{same}")
            parts.append(
                f"<tr><td>{escape(cam['name'])}</td><td>{cam.get('stream_losses', 0)}</td>"
                f"<td>{ago(cam.get('last_stream_loss_s'))}</td>"
                f"<td>{ago(cam.get('last_reconnect_s'))}</td>"
                f"<td>{cam.get('failed_connections', 0)}</td>"
                f"<td>{escape('; '.join(api)) or '-'}</td></tr>"
            )
        parts.append("</table>")
        parts.append(
            "<p class='note'>The log gives each event's own time. The web API is polled every "
            "15 seconds, so a no-signal count that went up is only known to lie between two "
            "polls.</p>"
        )
    ai = jb.get("last_ai_check")
    if ai:
        parts.append(
            f"<p>Last AI check: {escape(ai['name'] or '?')}, {ai['seconds_before']} s before "
            f"the crash, took {escape(str(ai.get('ms')))} ms.</p>"
        )
    parts.append(
        "<h2>Timeline</h2><p class='note'>Per minute, from 30 minutes before to 5 minutes "
        "after. Blue line: average; grey: highest; red: the crash.</p>"
    )
    last_label = None
    for s in data.get("series") or []:
        if s["label"] != last_label:
            unit = f" ({s['unit']})" if s["unit"] and s["unit"] != "B/s" else ""
            parts.append(f"<h3>{escape(s['label'])}{escape(unit)}</h3>")
            last_label = s["label"]
        vals = [p[1] for p in s["points"] if p[1] is not None]
        tops = [p[2] for p in s["points"] if p[2] is not None] or vals
        rng = f"{_fmt(min(vals), s['unit'])} – {_fmt(max(tops), s['unit'])}" if vals else "-"
        parts.append(
            f"<div class='row chart'><div class='n'>{escape(s['name'] or s['source'])}</div>"
            f"{_spark(s['points'], lo, hi, ts)}<div class='r'>{escape(rng)}</div></div>"
        )
    if not data.get("series"):
        parts.append("<p>The monitor has no measurements for this time.</p>")
    events = data.get("events") or []
    notes = data.get("notes") or []
    parts.append("<h2>Events</h2>")
    if events or notes:
        rows = [(e["offset_s"], e["source"], e["kind"].replace("_", " "), e.get("name") or "",
                 _describe(e)) for e in events]  # fmt: skip
        rows += [(n["offset_s"], "note", "note", "", n["text"]) for n in notes]
        rows.sort(key=lambda r: r[0])
        parts.append(
            "<table class='ev'><tr><th>Time</th><th>From</th><th>What</th><th>Camera or "
            "item</th><th>Details</th></tr>"
        )
        for off, src, kind, name, desc in rows:
            parts.append(
                f"<tr><td>{_offset(off)}</td><td>{escape(src)}</td><td>{escape(kind)}</td>"
                f"<td>{escape(name)}</td><td>{escape(desc)}</td></tr>"
            )
        parts.append("</table>")
    else:
        parts.append("<p>No events in this window.</p>")
    parts.append(
        f"<h2>Crash signature</h2><p><code>{escape(str(c.get('signature') or '?'))}</code></p>"
        "<p class='note'>The same signature across many crashes points at one fault inside "
        "Blue Iris, which Blue Iris support can look into. This page contains your camera "
        "names; remove them before sharing it.</p>"
        "<p class='note'>bi-doctor is not affiliated with Blue Iris or Perspective "
        "Software.</p></body></html>"
    )
    return "\n".join(parts)
