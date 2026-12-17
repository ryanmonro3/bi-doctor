# Stable formats

Other tools, later bi-doctor versions and your own scripts may depend on the
formats below. From release 0.1.0 they change only as described here.

## Versioning rules

* Every file format has a version number.
* **Adding** a field never changes the version. Readers must ignore fields they do
  not know.
* **Removing or renaming** a field, or changing what it means, raises the version.
  The change is listed in `CHANGELOG.md` under "Changed formats".
* bi-doctor reads the previous version of its own files and upgrades them when it
  next writes them. It refuses to overwrite a file written by a **newer** version,
  so a downgrade never silently drops settings.

## `findings.json` (version 1)

Written next to `findings.html` in every scan folder.

| Field | Meaning |
|---|---|
| `schema` | Always `"bi-doctor/findings"` |
| `schema_version` | `1` |
| `bi_doctor` | bi-doctor version that wrote the file |
| `bi_doctor_build` | The build: `commit` (short ID), `dirty` (built with uncommitted changes), `built` (UTC). `null` when run from a source checkout |
| `started`, `finished` | ISO 8601 times with offset |
| `blue_iris_version` | For example `"6.0.9.17"` |
| `cameras` | Number of cameras configured |
| `counts` | Findings per severity: `high`, `medium`, `low`, `info` |
| `summary` | Lines shown at the top of the report (added in 0.5): whether the stream losses are on the Wi-Fi links, and how often every camera lost its stream at the same moment. Empty when there is nothing to say |
| `findings[]` | See below |
| `rule_errors[]` | `rule_id`, `error` for any check that crashed |
| `probes[]` | Network test per device (address, loss, latency percentiles, port checks) |
| `api` | Live Blue Iris status, or `null` when no Blue Iris user is saved. Its `status` has the status fields bi-doctor reads and, since 0.5, `folders` (`name`, `used`, `age`, `size`) and `disks` (`disk`, `free`, `allocated`, `used`, `total`) |
| `log` | Log files read and the time span covered |
| `notes[]` | Things the scan could not do, in plain words |

Each finding:

| Field | Meaning |
|---|---|
| `key` | Stable identity, see below |
| `rule_id` | For example `"NET-001"` |
| `severity` | `high`, `medium`, `low` or `info` |
| `title`, `summary` | Plain-language description |
| `evidence[]`, `fix[]` | Lines of text |
| `category` | For example `"Network"` |
| `subject` | Display name of the camera, drive or service, or `null` |
| `subject_key` | Stable identity of the subject, or `""` |
| `docs` | Link to the rule's page |
| `muted` | `true` when muted in `config.json`. Muted findings are listed last and not included in `counts` |
| `muted_until`, `mute_reason` | End date (`YYYY-MM-DD`) or `null`, and the reason given, or `""` |

`counts` also has `muted`: the number of muted findings.

### `coverage` (added in 0.2)

What the scan could see, so that a missing finding is not read as "healthy":

| Field | Meaning |
|---|---|
| `inputs_missing` | Input -> why it was not available: `logs`, `camera_log` (the log's camera lines are in a format bi-doctor does not recognise), `ai_log` (no AI activity in the last 30 days), `history`, `sysinfo`, `probes`, `ping_data`, `api_attempt`, `api`, `api_cameras`, and for the checks that read the monitor's data: `monitor`, `monitor_api` (its Blue Iris web API data), `monitor_ai` (AI check times), `trend_data` (10 days of history), `trend_run` (3 days), `recordings` (the recording folders could be listed) and `storage_used` (Blue Iris's own used figure per folder). New inputs are added over time: readers must accept any |
| `not_evaluated` | Check ID -> why it could not be evaluated (one of the reasons above) |
| `api` | `status`: `not used`, `unavailable` (with `error`), `partial` or `ok`; `commands` (each command: `ok` or the error); `observed` (when each was answered) |
| `cameras` | Per camera: `name`, `key`, `state` (`healthy`, `no_signal`, `paused`, `disabled`, `unobservable`), `reason` when not observed |
### Finding keys

`key` is `<rule_id>@<subject_key>`, or just `<rule_id>` when the finding is not
about one thing. It is the same from scan to scan for the same problem, and is used
to recognise repeats, track history and mute findings.

| Subject | `subject_key` | Example |
|---|---|---|
| Camera | `camera:` + Blue Iris short name, lower case | `NET-001@camera:pool` |
| Router, internet test | `device:router`, `device:internet` | `NET-004@device:router` |
| Anything else (drive, service, a kind of thing) | `item:` + label, lower case | `STO-001@item:e:`, `TRD-001@item:memory` |
| A Blue Iris update | `update:` + the new version | `TRD-006@update:6.1.6.3` |

Renaming a camera's display name keeps its key. Changing its **short name** in Blue
Iris starts a new history, because Blue Iris itself treats that as a different
camera.

## Rule IDs

* An ID (`NET-001`) always means the same check. Its wording and thresholds may
  improve. If the check's meaning changes, it gets a new ID.
* A removed check's ID is never reused. Retired IDs are listed in
  `docs/rules/RETIRED.md`.

## `crash.json` (version 1)

Written next to `crash.html` in `reports\crashes\YYYYMMDD-HHMMSS\` (local time of the
crash) by the monitor, about 12 minutes after each Blue Iris crash, or by
`bidoctor report crash`. Times are UTC seconds; `offset_s` is seconds from the crash.

| Field | Meaning |
|---|---|
| `schema`, `schema_version` | `bi-doctor/crash`, `1` |
| `bi_doctor`, `bi_doctor_build` | The bi-doctor version and build that wrote it |
| `crash` | `ts`, `time` (local, ISO 8601), `signature` (as in STB-002), `version` (Blue Iris), `uptime_s`, `during_shutdown` (within 5 minutes of a planned Windows shutdown) |
| `window` | `from`, `to`: 30 minutes before to 5 minutes after |
| `just_before` | `headline` (sentences), `memory_pct` (highest share of the commit limit in the 5 minutes before), `memory_recorded` (false when no memory samples cover the crash), `cameras` (per camera: `name`, `stream_losses`, `last_stream_loss_s`, `last_reconnect_s`, `failed_connections`, `last_failed_s`, all from the log, in seconds before the crash; `api_no_signal`, a list of web API no-signal increases, each with `added`, `from_s` and `to_s` (the poll window in seconds before the crash, `to_s` negative when it ends after it), `spans_crash` and `matches_log_loss`), `last_ai_check`, `system_events`, `settings_changes` |
| `series` | Per measurement and subject: `source`, `metric`, `label`, `unit`, `subject`, `name`, `points` (`[minute start, mean, max]`) |
| `events` | `ts`, `offset_s`, `source`, `kind`, `subject`, `name`, `data` |
| `notes` | `ts`, `offset_s`, `text` |

Pages are kept for a year, at most 500.

## `daily.json` (version 1)

Written next to `daily.html` in `reports\daily\YYYY-MM-DD\` by the monitor shortly after
00:05 for the day before, or by `bidoctor report daily`. The day runs from local
midnight to midnight. Kept for a year.

| Field | Meaning |
|---|---|
| `schema`, `schema_version` | `bi-doctor/daily`, `1` |
| `date`, `from`, `to` | The day, and its start and end in UTC seconds |
| `coverage_pct` | Share of the day with ping measurements (the monitor was running) |
| `same_moment_losses` | How many times (nearly) every camera lost its stream within a minute (added in 0.5) |
| `trends` | Added in 0.6: what moved in the 7 days up to the end of the day against the 14 days before, one entry per series (see `dashboard.json`'s `trends`; `name` is the display name). Only series that moved; empty with under 10 days of history |
| `cameras` | Per camera: `stream_losses` (log), `no_signal_api` (API no-signal increases), `reconnects`, `offline`, `offline_minutes`, `fps`, `fps_lowest_minute`, `main_mbit`, `sub_mbit`, `link` (`pings`, `loss_pct`, `rtt_ms`, `rtt_p95_ms`, `port_ok_pct`), `ai_checks`, `ai_median_ms`, `ai_p95_ms` |
| `devices` | Router and internet: `name`, `link` |
| `crashes` | `ts`, `time`, `signature`, `during_shutdown`, `page` (crash page folder) |
| `blue_iris_starts` | Times Blue Iris started |
| `errors` | `decoder_issue`, `db_issue`, `ai_error`: counts per kind |
| `system_events` | Windows hardware, driver, disk, memory and shutdown events: counts |
| `memory` | `commit_pct`, `commit_pct_max` (share of the commit limit, RAM plus page file), `minutes_over_90`, `ram_pct`, `ram_pct_max`, `commit_limit_gb_min`, `commit_limit_gb_max` |
| `folders` | `name`, `used_gb`, `size_limit_gb`, `oldest_hours`, `age_limit_hours`, `over_quota_deletes` |
| `settings_changes`, `notes` | What changed (setting paths) and notes, with times |
| `findings` | `opened`, `resolved` (`key`, `rule_id`, `title`, `subject`, `severity`), `open_at_end` |

## `dashboard.json` (version 1, added in 0.3)

The data the dashboard page draws, built from the monitor's store (read only) by
`bidoctor dashboard` and written next to `dashboard.html` in
`reports\dashboard\YYYYMMDD-HHMMSS\` (the last 10 are kept). Copies of the daily
reports and crash pages in the period are in a `reports` folder next to it. Times are
UTC seconds.
Series are dense arrays on each range's own time grid, with `null` where there was no
data, so a gap is never drawn over.

| Field | Meaning |
|---|---|
| `schema`, `schema_version` | `bi-doctor/dashboard`, `1` |
| `generated_at`, `bi_doctor` | When it was made, and by which bi-doctor version |
| `now`, `newest_sample` | The end of the ranges, and the newest sample in the store |
| `names`, `connections` | Subject key to display name, and to `wifi` or `wired` |
| `ranges` | `24h` (one point a minute), `7d` (15 minutes) and `30d` (an hour; `90d` and so on with `--days`): `label`, `from`, `to`, `step`, `points`, and `series` |
| `ranges.*.series` | Per series: `source`, `subject`, `metric`, `unit`, `values` (mean); `min` and `max` in the 7- and 30-day ranges; `p95` for ping latency; `n` (how many) for log series such as AI check times. `uptime_h` (hours since Windows started, added after 0.6.0) is on the subject `system:pc` |
| `events` | `ts`, `kind`, `subject`, and `data` with only the fields listed for that kind (for example a crash's `signature`, `version` and `uptime_s`). Log lines, addresses and setting values are never included |
| `notes` | `ts`, `text` |
| `settings_changes` | `ts`, `kind`, `paths`: which settings changed, never their values |
| `trends` | Added in 0.6: the last 7 days against the 14 before, for every series: `subject`, `metric`, `label`, `unit`, `recent` and `base` (the median of the daily values), `change_pct` (`null` when it was 0 before), `per_week` (the slope), `direction` (`up`, `down` or `flat`), `verdict` (`worse`, `better`, `changed` or `same`), `days_held` (of the last 7 days, how many were on that side of the earlier median) and `days`. A change counts when it is at least 15% and a set size, and held on 5 of the last 7 days. Empty with under 10 days of history |
| `changes` | Added in 0.6: what moved after each change in the last 60 days (or the longest range if shorter), newest first: `ts`, `kinds` (`update`, `settings`, `windows`, `note`), `label` (Blue Iris versions, the names of changed settings, never their values; or the note's text), `version` (for an update), `window_days` (whole days on each side, at most 7; under 2: not enough data on both sides to say), `rows` (the series that moved, worse first, with the same fields as `trends`; `recent` is after the change and `base` before it), `same` (how many did not move), `crashes_before`, `crashes_after` |
| `findings` | Per tracked finding: `key`, `rule_id`, `subject`, `title`, `severity`, `state`, `muted`, `held`, `first_seen` (when the current or last occurrence started), `last_seen`, `resolved_at`, `times_opened`, and `spans`: `[opened, resolved]` pairs in the period, `resolved` `null` while still open |
| `timezone` | The Blue Iris PC's time zone: `name`, and `offsets`, `[from, UTC offset in seconds]` for each offset in force during the period, so the page shows that PC's local time wherever it is opened |
| `clock` | `24h` or `12h`: the clock the page starts on (the `clock` setting); the page has a switch for it |
| `links` | The copied reports in the period: `ts`, `kind` (`daily` or `crash`), `label`, `href` (relative to the page) |
| `coverage` | `first_sample`; `monitor_gaps` (stretches of 3 minutes or more with no data at all: the monitor was not running); `source_gaps` for `ping`, `api` and `perf` (stretches when the monitor ran but that source gave nothing, such as Blue Iris's web server being down) |

## `config.json` (version 1)

`%ProgramData%\bi-doctor\config\config.json`. Edit it with `bidoctor setup` where
possible.

| Field | Meaning |
|---|---|
| `config_version` | `1`. Missing means version 0 (before 0.1.0) |
| `connections` | Camera short name → `"wifi"` or `"wired"`. Version 0 used display names; both are still read |
| `location` | `latitude`, `longitude`, `source` (`"user"`, `"zip"` or `"blue-iris"`), or `null` |
| `location_zip` | The US ZIP code the location was looked up from (only when `source` is `"zip"`). Kept outside `location` so that bi-doctor 0.2 can still read the file |
| `scan_ping_seconds` | Length of the scan's network test (default 60) |
| `internet_target` | Address pinged as "Internet" (default `1.1.1.1`) |
| `monitor_enabled` | Reserved. Whether the monitor runs is decided by its scheduled task (`\bi-doctor\Monitor`) |
| `monitor_ping_seconds` | Monitor: seconds between pings to each device, 1–60 (default 1) |
| `retention_days` | Monitor: days of per-minute data to keep, 7–365 (default 30). Hourly summaries are kept for a year |
| `clock` | How times are shown in reports, findings and the dashboard: `24h` (14:05, the default) or `12h` (2:05 PM). Files meant for programs (JSON, folder names, logs) always use 24 hours |
| `setup_done` | `true` after `bidoctor setup` has run |
| `rules` | Per check ID or finding key: `enabled`, `muted`, `muted_until` (date), `reason`, `thresholds`; `moved_from` on a mute moved from a retired check (it covers only that check's case). See [settings.md](settings.md). Missing means no changes |

Number settings outside their range are clamped to the nearest limit. Unreadable
values use the default.

A damaged `config.json` stops bi-doctor with a message. It is never replaced with
defaults, because that would lose your settings.

## Data folder layout

```
%ProgramData%\bi-doctor\
  config\config.json
  data\              monitor data and API login state
  reports\scan-YYYYMMDD-HHMMSS\findings.html, findings.json
  reports\crashes\YYYYMMDD-HHMMSS\crash.html, crash.json
  reports\daily\YYYY-MM-DD\daily.html, daily.json
  reports\dashboard\YYYYMMDD-HHMMSS\dashboard.html, dashboard.json, reports\
  secret\bi-credentials.bin
```

All of it is readable only by SYSTEM and Administrators.

## Commands

`rules`, `rules off|on|set|reset`, `mute`, `unmute`, `monitor run [--minutes N]`,
`monitor status [--json]`, `monitor install [--yes]`, `monitor uninstall`, `note [text]`
and `compare [--at TIME] [--days N] [--json]` (0.6). `monitor status --json` has `usage`
(added in 0.6): per check, `opened`, `findings`, `days_open`, `open_now` and `muted_now` over
the last 30 days.
`report crash [--latest | --time TIME] [--no-open]` and
`report daily [--date DATE] [--no-open]` are stable too.

Command names and options used by the Start menu shortcuts (`app`, `scan`, `open`,
`dashboard`, `setup`, `set-credentials`, `monitor status`, `note`, `--pause`,
`--pause-on-error`, `--message-box`, `--home`) keep working. A command that is replaced keeps its old name as
an alias for at least one minor release.
