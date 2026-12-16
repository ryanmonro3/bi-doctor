"""Self-contained HTML page for scan findings (no external files or scripts)."""

from __future__ import annotations

from html import escape
from typing import Any

from bidoctor.rules.engine import wrong_finding_url

COLORS = {"high": "#c0392b", "medium": "#d68910", "low": "#2e86c1", "info": "#7f8c8d"}

CSS = """
body{font-family:Segoe UI,Arial,sans-serif;margin:2rem auto;max-width:960px;color:#222;
line-height:1.45;padding:0 1rem}
h1{margin-bottom:.2rem}.meta{color:#666;margin-top:0}
.counts span{display:inline-block;margin-right:1rem;font-weight:600}
.f{border:1px solid #ddd;border-left:6px solid #999;border-radius:4px;padding:.6rem 1rem;
margin:1rem 0}.f h2{font-size:1.05rem;margin:.2rem 0}
.sev{font-size:.75rem;text-transform:uppercase;font-weight:700;color:#fff;padding:.1rem .4rem;
border-radius:3px;margin-right:.5rem}.cat{color:#666;font-size:.85rem}
ul{margin:.3rem 0 .3rem 1.2rem;padding:0}.label{font-weight:600;margin-top:.4rem}
table{border-collapse:collapse;margin:.5rem 0}td,th{border:1px solid #ddd;padding:.25rem .5rem;
font-size:.9rem;text-align:left}code{font-size:.85rem;word-break:break-all}
.note{color:#666}.key{color:#888;font-size:.8rem;margin-top:.4rem}
details{margin:1.5rem 0}summary{cursor:pointer}
:root{color-scheme:light dark}
@media (prefers-color-scheme:dark){body{background:#0b1220;color:#d6dde8}
a{color:#93c5fd}.meta,.cat,.note,.key{color:#94a3b8}.f,td,th{border-color:#334155}
.f{background:#111a2b}h1,h2,h3{color:#f1f5f9}}
"""


def _list(items: list[str]) -> str:
    if not items:
        return ""
    return (
        "<ul>"
        + "".join(
            f"<li><code>{escape(i)}</code></li>"
            if i.startswith("reg ")
            else f"<li>{escape(i)}</li>"
            for i in items
        )
        + "</ul>"
    )


def _build_text(data: dict[str, Any]) -> str:
    """The version and build that wrote the report, from the report itself."""
    version = str(data.get("bi_doctor", ""))
    info = data.get("bi_doctor_build")
    if not isinstance(info, dict) or not info.get("commit"):
        return version
    commit = str(info["commit"]) + ("+changes" if info.get("dirty") else "")
    return f"{version} (build {commit})"


def _local(iso: Any) -> str:
    """An ISO time from findings.json (UTC) as this PC's local time."""
    from datetime import datetime

    try:
        from bidoctor.core import timefmt

        return timefmt.stamp(datetime.fromisoformat(str(iso)).astimezone())
    except ValueError:
        return str(iso or "")[:19]


def render(data: dict[str, Any]) -> str:
    counts = data.get("counts", {})
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        "<title>bi-doctor scan</title>",
        f"<style>{CSS}</style></head><body>",
        "<h1>bi-doctor scan</h1>",
        f"<p class='meta'>Blue Iris {escape(str(data.get('blue_iris_version') or '?'))}, "
        f"{escape(str(data.get('cameras', 0)))} cameras. "
        f"Scanned {escape(_local(data.get('started')))} (this PC's time) "
        f"with bi-doctor {escape(_build_text(data))}.</p>",
        "<p class='counts'>"
        + "".join(
            f"<span style='color:{COLORS[k]}'>{escape(str(counts.get(k, 0)))} {k}</span>"
            for k in ("high", "medium", "low", "info")
        )
        + "</p>",
    ]
    summary = [str(s) for s in data.get("summary") or []]
    if summary:
        parts.append(
            "<ul class='summary'>" + "".join(f"<li>{escape(s)}</li>" for s in summary) + "</ul>"
        )
    findings = data.get("findings", [])
    active = [f for f in findings if not f.get("muted")]
    muted = [f for f in findings if f.get("muted")]
    if not active:
        parts.append("<p>No problems found.</p>")
    for f in active:
        parts.extend(_finding(f))
    if muted:
        parts.append(
            f"<details><summary><b>{len(muted)} muted</b> (not counted above; "
            "<code>bidoctor unmute &lt;key&gt;</code> shows them again)</summary>"
        )
        for f in muted:
            parts.extend(_finding(f))
        parts.append("</details>")
    _tail(parts, data)
    return "\n".join(parts)


def _finding(f: dict[str, Any]) -> list[str]:
    # Colours come from a fixed palette, never from user text. Muted findings are grey.
    color = COLORS["info"] if f.get("muted") else COLORS.get(f["severity"], "#999")
    docs = str(f.get("docs") or "")
    rule = escape(str(f["rule_id"]))
    link = f"<a href='{escape(docs)}'>{rule}</a>" if docs.startswith("https://") else rule
    parts = [
        f"<div class='f' style='border-left-color:{color}'>",
        f"<h2><span class='sev' style='background:{color}'>{escape(f['severity'])}</span>"
        f"{escape(f['title'])}"
        + (f" — {escape(f['subject'])}" if f.get("subject") else "")
        + "</h2>",
        f"<div class='cat'>{escape(str(f['category']))} · {link}</div>",
    ]
    if f.get("muted"):
        until = f" until {f['muted_until']}" if f.get("muted_until") else ""
        reason = f": {f['mute_reason']}" if f.get("mute_reason") else ""
        parts.append(f"<p class='note'>Muted{escape(until)}{escape(reason)}</p>")
    parts.append(f"<p>{escape(f['summary'])}</p>")
    if f.get("evidence"):
        parts.append("<div class='label'>Evidence</div>" + _list(f["evidence"]))
    if f.get("fix"):
        parts.append("<div class='label'>What to do</div>" + _list(f["fix"]))
    key = escape(str(f.get("key") or f["rule_id"]))
    verb = "unmute" if f.get("muted") else "mute"
    parts.append(
        f"<div class='key'>Key <code>{key}</code> · to {verb}: "
        f"<code>bidoctor {verb} {key}</code> · "
        f"<a href='{escape(wrong_finding_url(str(f['rule_id'])))}'>Was this finding wrong?</a>"
        "</div>"
    )
    parts.append("</div>")
    return parts


def _tail(parts: list[str], data: dict[str, Any]) -> None:
    _coverage(parts, data.get("coverage") or {})
    probes = data.get("probes") or []
    if probes:
        parts.append(
            "<h2>Network test</h2><table><tr><th>Device</th><th>Address</th>"
            "<th>Loss</th><th>Median</th><th>95th pct</th><th>Port</th></tr>"
        )
        for p in probes:
            port = f"{p['port_ok']}/{p['port_checks']}" if p.get("port") else "-"
            med = f"{p['median_ms']:.0f} ms" if p.get("median_ms") is not None else "-"
            p95 = f"{p['p95_ms']:.0f} ms" if p.get("p95_ms") is not None else "-"
            parts.append(
                f"<tr><td>{escape(str(p['name']))}</td><td>{escape(str(p['address']))}</td>"
                f"<td>{p['loss_pct']:.0f}%</td><td>{med}</td><td>{p95}</td>"
                f"<td>{escape(port)}</td></tr>"
            )
        parts.append("</table>")
    for n in data.get("notes") or []:
        parts.append(f"<p class='note'>{escape(n)}</p>")
    for e in data.get("rule_errors") or []:
        parts.append(
            f"<p class='note'>Rule {escape(e['rule_id'])} failed: {escape(e['error'])}</p>"
        )
    parts.append(
        "<p class='note'>bi-doctor is not affiliated with Blue Iris or Perspective "
        "Software.</p></body></html>"
    )


STATE_TEXT = {"healthy": "healthy", "no_signal": "no signal", "paused": "paused",
              "disabled": "disabled", "unobservable": "not observed"}  # fmt: skip


def _coverage(parts: list[str], cov: dict[str, Any]) -> None:
    """What could not be checked: missing findings there do not mean healthy."""
    cams = cov.get("cameras") or []
    if cams and (cov.get("api") or {}).get("status") not in (None, "not used"):
        parts.append("<h2>Live cameras</h2><table><tr><th>Camera</th><th>State</th></tr>")
        for c in cams:
            state = STATE_TEXT.get(c.get("state"), str(c.get("state")))
            reason = f" ({c['reason']})" if c.get("reason") else ""
            parts.append(
                f"<tr><td>{escape(str(c.get('name')))}</td><td>{escape(state + reason)}</td></tr>"
            )
        parts.append("</table>")
    missing = cov.get("not_evaluated") or {}
    if missing:
        by_reason: dict[str, list[str]] = {}
        for rule_id, reason in sorted(missing.items()):
            by_reason.setdefault(reason, []).append(rule_id)
        parts.append("<h2>Not checked</h2><ul>")
        for reason, ids in by_reason.items():
            parts.append(f"<li>{escape(', '.join(ids))}: {escape(reason)}</li>")
        parts.append("</ul>")
