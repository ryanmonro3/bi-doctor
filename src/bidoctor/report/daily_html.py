"""Self-contained HTML page for one day of the monitor's data."""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Any

from bidoctor.core import timefmt
from bidoctor.monitor.daily import headline
from bidoctor.report.findings_html import CSS as BASE_CSS
from bidoctor.report.findings_html import _build_text

CSS = (
    BASE_CSS
    + """
.head{border-left:6px solid #2e86c1;padding:.4rem 1rem;background:#f2f7fb;margin:1rem 0}
td.n{text-align:right}.bad{color:#c0392b;font-weight:600}
@media (prefers-color-scheme:dark){.head{background:#0f2236}.bad{color:#f87171}}
"""
)


def _v(v: Any, unit: str = "", bad: bool = False) -> str:
    if v is None or v == "":
        return "<td class='n'>-</td>"
    text = f"{v}{(' ' + unit) if unit else ''}"
    return f"<td class='n{' bad' if bad else ''}'>{escape(text)}</td>"


def _table(head: list[str], rows: list[str]) -> str:
    return (
        "<table><tr>" + "".join(f"<th>{escape(h)}</th>" for h in head) + "</tr>"
        + "".join(rows) + "</table>"
    )  # fmt: skip


def _when(c: dict[str, Any]) -> str:
    if isinstance(c.get("ts"), int):
        return timefmt.clock(datetime.fromtimestamp(c["ts"]), seconds=True)
    return str(c.get("time") or "")


def render(d: dict[str, Any]) -> str:
    day = d["date"]
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>bi-doctor daily report {escape(day)}</title>",
        f"<style>{CSS}</style></head><body>",
        f"<h1>Daily report, {escape(day)}</h1>",
        f"<p class='meta'>The monitor recorded {d['coverage_pct']:.0f}% of the day. "
        f"Written by bi-doctor {escape(_build_text(d))}.</p>",
        "<div class='head'><ul>",
        *[f"<li>{escape(h)}</li>" for h in headline(d)],
        "</ul></div>",
        "<h2>Cameras</h2>",
    ]
    rows = []
    for c in d["cameras"]:
        link = c["link"]
        losses = c["stream_losses"] + c["no_signal_api"]
        rows.append(
            f"<tr><td>{escape(c['name'])}</td>"
            + _v(losses, bad=losses >= 10)
            + _v(c["reconnects"])
            + _v(c["offline_minutes"] or None, "min", bad=bool(c["offline_minutes"]))
            + _v(c["fps"])
            + _v(c["fps_lowest_minute"])
            + _v(c["main_mbit"])
            + _v(c["sub_mbit"])
            + _v(link["loss_pct"], "%", bad=(link["loss_pct"] or 0) >= 2)
            + _v(link["rtt_ms"], "ms")
            + _v(link["rtt_p95_ms"], "ms", bad=(link["rtt_p95_ms"] or 0) >= 100)
            + _v(link["port_ok_pct"], "%")
            + _v(c["ai_checks"] or None)
            + _v(c["ai_median_ms"], "ms", bad=(c["ai_median_ms"] or 0) >= 2000)
            + "</tr>"
        )
    parts.append(
        _table(
            ["Camera", "Stream losses", "Reconnects", "Offline", "FPS", "Lowest FPS (minute)",
             "Main Mbit/s", "Sub Mbit/s", "Ping loss", "Ping", "Ping 95th pct", "Port answering",
             "AI checks", "AI median"],
            rows,
        )
    )  # fmt: skip
    parts.append(
        "<p class='note'>Stream losses count the Blue Iris log's stream-loss lines and the "
        "increases of Blue Iris's no-signal count seen through its web API.</p>"
    )
    if d["devices"]:
        parts.append("<h2>Router and internet</h2>")
        parts.append(
            _table(
                ["Device", "Ping loss", "Ping", "Ping 95th pct"],
                [
                    f"<tr><td>{escape(x['name'])}</td>"
                    + _v(x["link"]["loss_pct"], "%", bad=(x["link"]["loss_pct"] or 0) >= 2)
                    + _v(x["link"]["rtt_ms"], "ms")
                    + _v(x["link"]["rtt_p95_ms"], "ms")
                    + "</tr>"
                    for x in d["devices"]
                ],
            )
        )
    parts.append("<h2>Blue Iris</h2>")
    if d["crashes"]:
        rows = []
        for c in d["crashes"]:
            note = " (during a Windows shutdown)" if c["during_shutdown"] else ""
            page = f"../../crashes/{escape(c['page'])}/crash.html"
            rows.append(
                f"<tr><td>{escape(_when(c))}</td><td><code>{escape(str(c['signature']))}"
                f"</code>{escape(note)}</td><td><a href='{page}'>crash page</a></td></tr>"
            )
        parts.append(_table(["Crash", "Signature", ""], rows))
    else:
        parts.append("<p>No crashes.</p>")
    parts.append(f"<p>Blue Iris started {d['blue_iris_starts']} time(s).</p>")
    errors = {k: v for k, v in d["errors"].items() if v}
    if errors:
        labels = {"decoder_issue": "Decoder or recording", "db_issue": "Database",
                  "ai_error": "AI"}  # fmt: skip
        parts.append(
            _table(
                ["Errors in the Blue Iris log", "Kinds"],
                [
                    f"<tr><td>{escape(labels.get(k, k))}</td><td>"
                    + escape(", ".join(f"{kind} ({n})" for kind, n in v.items()))
                    + "</td></tr>"
                    for k, v in errors.items()
                ],
            )
        )
    if d["system_events"]:
        parts.append(
            "<p>Windows reported: "
            + escape(
                ", ".join(f"{k.replace('_', ' ')} ({n})" for k, n in d["system_events"].items())
            )
            + ".</p>"
        )
    mem = d.get("memory") or {}
    if mem.get("commit_pct") is not None:
        parts.append("<h2>Memory</h2>")
        lim = (mem.get("commit_limit_gb_min"), mem.get("commit_limit_gb_max"))
        lim_text = (
            "-"
            if None in lim
            else f"{lim[0]:.1f} GB"
            if lim[0] == lim[1]
            else f"{lim[0]:.1f} – {lim[1]:.1f} GB"
        )
        parts.append(
            _table(
                ["", "Average", "Highest"],
                [
                    "<tr><td>Committed, share of the limit (RAM + page file)</td>"
                    + _v(mem["commit_pct"], "%")
                    + _v(mem.get("commit_pct_max"), "%", bad=(mem.get("commit_pct_max") or 0) >= 90)
                    + "</tr>",
                    "<tr><td>RAM in use</td>"
                    + _v(mem.get("ram_pct"), "%")
                    + _v(mem.get("ram_pct_max"), "%")
                    + "</tr>",
                ],
            )
        )
        parts.append(
            f"<p>Commit limit during the day: {escape(lim_text)}. Minutes above 90%: "
            f"{mem.get('minutes_over_90', 0)}. Windows grows a system-managed page file when "
            "committed memory nears the limit; running out is a common cause of crashes.</p>"
        )
    if d["folders"]:
        parts.append("<h2>Storage</h2>")
        rows = []
        for f in d["folders"]:
            size_bad = bool(
                f["size_limit_gb"] and f["used_gb"] and f["used_gb"] > f["size_limit_gb"]
            )
            rows.append(
                f"<tr><td>{escape(f['name'])}</td>"
                + _v(f["used_gb"], "GB", bad=size_bad)
                + _v(f["size_limit_gb"], "GB")
                + _v(f["oldest_hours"], "h")
                + _v(f["age_limit_hours"], "h")
                + _v(f["over_quota_deletes"] or None)
                + "</tr>"
            )
        parts.append(
            _table(
                ["Folder", "Used", "Size limit", "Oldest file", "Age limit", "Over-quota deletes"],
                rows,
            )  # fmt: skip
        )
    trends = d.get("trends") or []
    if trends:
        parts.append(
            "<h2>Trends</h2><p>What changed: the 7 days up to the end of this day against "
            "the 14 days before. Only series that moved are listed.</p>"
        )
        order = {"worse": 0, "changed": 1, "better": 2}
        rows = []
        for r in sorted(trends, key=lambda r: (order.get(r["verdict"], 3), r["label"], r["name"])):
            arrow = "&uarr;" if r["direction"] == "up" else "&darr;"
            pct = f"{r['change_pct']:+d}%" if r.get("change_pct") is not None else "new"
            unit = f" {r['unit']}" if r.get("unit") else ""
            rows.append(
                f"<tr><td>{escape(r['name'])}</td><td>{escape(r['label'])}</td>"
                f"<td class='n{' bad' if r['verdict'] == 'worse' else ''}'>{arrow} {pct}</td>"
                f"<td class='n'>{r['base']:g}{escape(unit)}</td>"
                f"<td class='n'>{r['recent']:g}{escape(unit)}</td>"
                f"<td>{escape(r['verdict'])}</td></tr>"
            )
        parts.append(_table(["Where", "What", "Change", "Before", "Last 7 days", ""], rows))
    f = d["findings"]
    parts.append(f"<h2>Findings</h2><p>{f['open_at_end']} open at the end of the day.</p>")
    for label, items in (("New", f["opened"]), ("Resolved", f["resolved"])):
        if items:
            parts.append(f"<h3>{label}</h3><ul>")
            for x in items:
                subject = f" ({x['subject']})" if x.get("subject") else ""
                parts.append(
                    f"<li>[{escape(str(x.get('severity') or ''))}] "
                    f"{escape(x.get('title') or x['key'])}{escape(subject)}</li>"
                )
            parts.append("</ul>")
    if d["settings_changes"] or d["notes"]:
        parts.append("<h2>Changes and notes</h2><ul>")
        items = [(s["ts"], f"{s['kind'].replace('_', ' ')}: {', '.join(s['paths'])}")
                 for s in d["settings_changes"]]  # fmt: skip
        items += [(n["ts"], f"Note: {n['text']}") for n in d["notes"]]
        for ts, text in sorted(items):
            parts.append(f"<li>{timefmt.clock(datetime.fromtimestamp(ts))} {escape(text)}</li>")
        parts.append("</ul>")
    parts.append(
        "<p class='note'>Graphs of this day and the days around it: Start menu &gt; bi-doctor &gt; "
        "bi-doctor (the app's Dashboard), or <code>bidoctor dashboard</code> in an administrator "
        "window.</p>"
    )
    parts.append(
        "<p class='note'>bi-doctor is not affiliated with Blue Iris or Perspective "
        "Software.</p></body></html>"
    )
    return "\n".join(parts)
