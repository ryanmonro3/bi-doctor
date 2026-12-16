# Changing what bi-doctor reports

Every finding can be muted, every check can be turned off, and some checks have
thresholds you can change. The settings are kept in the `rules` section of
`config.json` and apply from the next scan. The commands below need an
administrator Command Prompt, because the config folder is readable only by
administrators.

## See the checks and their settings

```
bidoctor rules
bidoctor rules --thresholds
```

Checks that are off, muted or changed are marked, for example `[off]` or
`[p95_ms=400]`.

## Mute a finding

Muting is for a finding you know about and accept for now, such as a camera you
are about to replace. A muted finding still appears in the report, greyed out
under "muted", but is not counted.

Each finding in the report shows its key and the command to mute it:

```
bidoctor mute NET-001@camera:pool --days 14 --reason "new access point"
bidoctor mute NET-001@camera:pool --until 2026-12-31
bidoctor mute NET-001@camera:pool
bidoctor unmute NET-001@camera:pool
```

Without `--days` or `--until`, the mute lasts until you unmute it. A mute with an
end date is in force through that date.

Mute a whole check with its ID (`bidoctor mute NET-007`). To mute a check but keep
seeing one finding, mute the check and unmute that finding's key.

Keys use the camera's Blue Iris **short name**, so renaming a camera's display
name keeps its mutes. Keys that contain a space (drives, services) need quotes:
`bidoctor mute "SEC-003@item:intel amt"`.

A check that was retired and replaced keeps its page (see
[RETIRED.md](rules/RETIRED.md)). A mute for one camera's finding of a retired check
moves to the check that took over and keeps its meaning (for example NET-005's moves to
NET-001 and covers only a wired camera's few losses a day); a mute or setting for the
whole retired check does not move, because it would then cover more than it did, and the
scan says so in its notes.
To see which checks are worth muting or loosening, `bidoctor monitor status` lists the
checks that opened most in the last 30 days, with the days they were open and how many
are muted now (the app's Findings page shows the same).
## Turn a check off

```
bidoctor rules off NET-004
bidoctor rules on NET-004
```

A check that is off does not run at all. Each scan lists the checks that are off
in its notes, so it is never silently forgotten.

## Change a threshold

```
bidoctor rules set NET-003 p95_ms 400
bidoctor rules reset NET-003 p95_ms
bidoctor rules reset NET-003
```

Each check's page under [docs/rules](rules/) lists its thresholds and defaults.
Checks that depend on each other share thresholds, so they stay consistent. For
example, [API-002](rules/API-002.md) decides that a link is poor with
[NET-003](rules/NET-003.md)'s limits.

## Monitor settings

Two values in `config.json` control the monitor (see [formats](formats.md#configjson-version-1)):

| Key | Default | Range | Meaning |
|---|---|---|---|
| `monitor_ping_seconds` | 1 | 1–60 | Seconds between pings to each camera, the router and the internet |
| `retention_days` | 30 | 7–365 | Days of one-minute detail to keep; hourly summaries are kept for a year |

The monitor reads them when it starts. After changing one, restart Windows, or run
`bidoctor monitor uninstall` and then `bidoctor monitor install`. Your data is kept.

## Clock

Times in reports, findings and the dashboard are shown on a 24-hour clock (14:05) by
default. To use a 12-hour clock (2:05 PM), answer the clock question in `bidoctor setup`
(or the bi-doctor app's Setup page), or set `"clock": "12h"` in `config.json`. The
change applies from the next report; the monitor picks it up when it restarts. The
dashboard also has a 24 h / 12 h switch in its header. Files meant for programs (JSON,
folder names, logs) always use 24 hours.

## Light or dark

The dashboard and the reports follow Windows's light or dark setting (Settings >
Personalization > Colors). The dashboard's header also has an Auto / ☀️ / 🌙 switch;
the browser remembers the choice.

## Editing config.json by hand

The commands only write the `rules` section, for example:

```json
"rules": {
  "NET-004": {"enabled": false},
  "NET-001@camera:pool": {"muted": true, "muted_until": "2026-12-31", "reason": "new access point"},
  "NET-003": {"thresholds": {"p95_ms": 400}}
}
```

A mistake in this section, such as a date that cannot be read, stops bi-doctor
with a message naming the entry. Your file is never replaced. Entries for checks
that do not exist, and thresholds a check does not have, are ignored and listed
in the scan's notes.
