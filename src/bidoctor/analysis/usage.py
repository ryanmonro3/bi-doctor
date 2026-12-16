"""How often each check opened, and for how long (0.6): which checks are noisy, from the
monitor's own record of its findings (the ``finding_opened`` and ``finding_resolved``
events and the ``findings`` table). Local only: nothing leaves the PC, and the counts name
checks, not cameras or addresses.

A check that is usually muted when it opens, or that opens over and over, is the next
candidate for a looser limit or retirement.
"""

from __future__ import annotations

DAY = 86400


def usage_counts(store, now: int, days: int = 30, known: set[str] | None = None) -> list[dict]:
    """Per check (rule ID) over the last ``days``: ``opened`` (times a finding opened),
    ``findings`` (different findings, such as cameras), ``days_open`` (all findings
    together, so two cameras open for a day are 2), ``open_now``, ``muted_now``. Most
    opened first. A finding already open when the period began counts its days from the
    start of it (not as an opening). ``known``: leave out checks not in this set (retired
    ones)."""
    since = now - days * DAY
    # key -> [[opened, closed or None, counts as an opening]]
    spans: dict[str, list[list]] = {}
    rule_of: dict[str, str] = {}
    events = [
        (e.ts, kind == "finding_resolved", e)
        for kind in ("finding_opened", "finding_resolved")
        for e in store.events(kind, since=since, until=now + 1)
    ]
    for _ts, resolved, e in sorted(events, key=lambda x: (x[0], x[1])):
        rule_of[e.subject_key] = str((e.data or {}).get("rule_id") or e.subject_key.split("@")[0])
        s = spans.setdefault(e.subject_key, [])
        if not resolved:
            s.append([e.ts, None, True])
        elif s and s[-1][1] is None:
            s[-1][1] = e.ts
        else:  # resolved in the period, opened before it
            s.append([since, e.ts, False])
    tracked = {f.key: f for f in store.findings()}
    for key, f in tracked.items():
        if f.state == "open" and not any(sp[1] is None for sp in spans.get(key, [])):
            rule_of[key] = f.rule_id  # open since before the period
            spans.setdefault(key, []).insert(0, [since, None, False])
    out: dict[str, dict] = {}

    def row(rule: str) -> dict:
        return out.setdefault(
            rule,
            {"rule_id": rule, "opened": 0, "findings": 0, "days_open": 0.0, "open_now": 0,
             "muted_now": 0},
        )  # fmt: skip

    for key, ss in spans.items():
        r = row(rule_of[key])
        r["findings"] += 1
        for opened, closed, counts in ss:
            r["opened"] += 1 if counts else 0
            r["days_open"] += ((closed if closed is not None else now) - max(opened, since)) / DAY
    for f in tracked.values():
        if f.state == "open":
            r = row(f.rule_id)
            r["open_now"] += 1
            r["muted_now"] += 1 if f.muted else 0
    rows = [r for r in out.values() if r["opened"] or r["open_now"] or r["days_open"]]
    if known is not None:
        rows = [r for r in rows if r["rule_id"] in known]
    for r in rows:
        r["days_open"] = round(r["days_open"], 1)
    rows.sort(key=lambda r: (-r["opened"], -r["days_open"], r["rule_id"]))
    return rows


def usage_line(r: dict) -> str:
    """ "NET-003: opened 14 times, 62 days open in all, 4 muted now"."""
    times = "once" if r["opened"] == 1 else f"{r['opened']} times"
    days = r["days_open"]
    parts = [f"opened {times}", f"{days:g} {'day' if days == 1 else 'days'} open in all"]
    if r["muted_now"]:
        parts.append(f"{r['muted_now']} muted now")
    return f"{r['rule_id']}: " + ", ".join(parts)
