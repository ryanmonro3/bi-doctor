# 🗺️ Roadmap

✅ released · 🧪 built, in testing · 🗓️ planned · 💡 ideas for later

## ✅ v0.1 — Scan and findings
- Installer with a private, signature-checked Python; upgrade and uninstall
- Start menu shortcuts: Run setup, Run scan, Open latest report, Set Blue Iris user,
  Monitor status, Add note
- Blue Iris discovery (version 6; version 5 tested with synthetic data only), log
  reading in any regional date format
- Crash, event and system history
- Rules engine and first rule set; `bidoctor scan` and `bidoctor setup`
- Optional Blue Iris API login (a limited user) for live stream health

## ✅ v0.2 — Monitor
- Background monitor as a SYSTEM scheduled task (standard library only,
  below-normal priority, restarted if it stops); installed only with consent
- Pings every second, port checks, the Blue Iris API, the Blue Iris log, Windows
  events, process and GPU counters, settings snapshots with differences
- SQLite store: one-minute detail for 30 days, hourly summaries for a year
- Checks from the logs: crashes after stream drops, decoder and database errors,
  failed web logins, AI times and errors, hardware errors and driver resets
- Findings over time: the checks run every 15 minutes; each finding is tracked
  as open, still open or resolved; muting and thresholds in `config.json`
- A page per Blue Iris crash: a timeline from 30 minutes before to 5 minutes
  after, and what happened just before it; `bidoctor report crash`
- Notes on the timeline (`bidoctor note`)
- A daily report
- Checks that cannot look say so ("Not checked" with the reason) instead of
  looking clear; the monitor holds their findings open
- Stream losses at certain times of day (NET-007, replacing NET-002): blocks,
  spikes, daylight or not, cameras that share the hours
- Frame rates compared with what each camera usually sends (API-002)
- Tested for a week on a real Blue Iris PC
## ✅ v0.3 — Dashboard
- A page in your browser, made on request from the monitor's data (`bidoctor
  dashboard` or a Start menu shortcut); no web server or open port (0.4's app added a
  local one)
  ([design](docs/design/0.3-dashboard.md))
- Graphs over time: camera frame rate and bitrate, network loss and latency, Blue
  Iris and the PC's memory, CPU and graphics processor, AI check times; one cursor
  across every chart, zoom and a large view (a day to a year)
- A timeline of crashes, starts, settings changes, notes, findings, Windows events and
  Blue Iris database errors; findings seen in a chosen period; gauges; losses by hour
- Light and dark, 12- or 24-hour clock, the Blue Iris PC's local time everywhere
- Setup takes a US ZIP code (looked up on the PC) instead of latitude and longitude
## ✅ v0.4 — The bi-doctor app
- One Start menu entry opens bi-doctor in your browser: the dashboard live, findings,
  reports, Run scan with progress, setup and notes as forms, monitor status always
  shown
- A local web server that runs only while the app is open, on 127.0.0.1, with a
  one-time key per launch, a session token in a header (not a cookie), and Host and
  Origin checks; the Blue Iris password stays out of it
- Start menu: bi-doctor, Set Blue Iris user and Uninstall; the older shortcuts with
  `install.ps1 -ClassicShortcuts`. A first install asks the setup questions in the
  installer's window
## ✅ v0.4.1 — Reliability
- The monitor's timing follows a steady clock: Windows setting the time back no longer
  stalls collection; clock changes show on the timeline
- The minutes before a crash, shutdown or hardware error are saved at once
- Opening the dashboard or the app no longer reads the whole database
- A saved Blue Iris login that keeps failing waits longer each time (up to a day)
- Pages allow only their own scripts (no inline scripts)
## ✅ v0.5 — Better checks
- Fewer, clearer findings (from an outside review): NET-005 folded into NET-001 with a
  lower limit for wired cameras; NET-006 becomes a summary line; API-004 becomes the
  reason the live checks were not run; Remote Desktop listening is info; the public
  firewall check only on a Public network; recordings on the Windows drive only when
  it is nearly full or wearing out; NET-003 judged on the monitor's ping history;
  SYS-001 against the location from setup
- New checks: Blue Iris banned a local address; Blue Iris 5 leftovers; Blue Iris not
  running as a service; the web server stopped answering; days until storage is full
- The monitor watching itself: a finding when it stopped recording or a source failed
  for long
- From the Blue Iris log: the AI losing the graphics processor (AI-003); a slow
  nightly database compaction (DB-002); an AI server that does not respond (AI-004)
- From the recording files: gaps where clips are cut by size (STO-006); files Blue Iris
  no longer counts (DB-003)
- Recording turned off by a schedule or pause stays *Needs evidence*: the test PC uses
  no schedule
## ✅ v0.6 — Analyzer
- Trends over days and weeks, from the monitor's history: Blue Iris's memory or handles
  climbing, a link getting worse, stream losses rising, fewer frames, slower AI
  (TRD-001 to TRD-005), and a Trends section on the dashboard and in the daily report
- Before and after a change: after a Blue Iris update, a changed setting or a note, what
  moved in the days since against the same days before (the dashboard's "What changed",
  `bidoctor compare`), and a finding when things got worse after an update (TRD-006)
- What comes before crashes (any event or condition, TRD-007) and before a camera's
  bursts of stream losses (its link, other cameras, Blue Iris's load, TRD-008). Daylight
  stays with NET-007
- A health tile per camera (normal, warning, critical) on the dashboard, which the app
  shows; how often each check opened in the last 30 days (`bidoctor monitor status`, the
  app's Findings page); a "Was this finding wrong?" link on every finding
- Design and what the test PC showed: [0.6 analysis design](docs/design/0.6-analyzer.md)
## 🗓 v0.7 — Share-safe export and support bundle
- An export with names and addresses removed, for forums and Blue Iris support (crash
  signature, dump location, timeline)
## 🗓 v0.8 — Alerts and email
- Optional alerts (a Windows notification, then email, MQTT or a webhook) and a daily
  summary

## 💡 Later
- Bring your own AI (moved out of 0.6): an easy way to give an AI assistant bi-doctor's
  data for deeper analysis and troubleshooting. bi-doctor itself sends nothing; you
  choose what to share and with which AI:
  - a self-describing export of a period or an incident (findings, timeline,
    summaries, what each field means), with names and addresses removed by
    default, ready to attach to an AI chat
  - a local, read-only connection (an MCP server) so AI tools on this PC can
    query the monitor's data and findings directly, with no network port opened
- Copy the data to a second PC for analysis there
- A Windows installer (.exe or .msi) instead of the zip
- Prometheus metrics export; Home Assistant / MQTT integration
- Update notifications for new bi-doctor releases
- Not planned: camera clock checks through ONVIF. bi-doctor sends nothing to cameras
  beyond pings and port checks
