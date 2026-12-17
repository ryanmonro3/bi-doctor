# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.6.1] - 2026-12-16
### Added
- The dashboard shows how long the PC has been up and since when ("PC uptime" in At a
  glance, and a chart under This PC where a restart is a drop to zero), and how long Blue
  Iris has been running. The monitor records Windows' uptime (`uptime_h`, every 15 seconds,
  from `GetTickCount64`, so with Fast Startup only Restart resets it, as in Task Manager).
  A Blue Iris start after a crash now shows on the timeline and counts as a start.

## [0.6.0] - 2026-12-16
### Added
- Trends, a new area of checks from the monitor's history (`analysis/trends.py`):
  TRD-001 Blue Iris's memory or handles climbing through a run, with the days until the
  PC's commit limit at that rate; TRD-002 a link getting worse (ping time or loss);
  TRD-003 a camera's stream losses rising; TRD-004 a camera sending fewer frames than
  it used to; TRD-005 AI checks getting slower. TRD-002 to TRD-005 compare the last 7
  days with the 14 before, on most days, and need 10 days of history.
- Trends in the dashboard (a new section) and in the daily report: the last 7 days
  against the 14 before for every series (ping time and loss, frame rate, bitrate, AI
  time, stream losses a day, Blue Iris memory, handles and CPU, committed memory), with
  an arrow and the change; worse ones first. Only changes that held on 5 of the last 7
  days are shown. `dashboard.json` and `daily.json` have a `trends` field.
- What changed, a new dashboard section: after each Blue Iris update (a different version
  at a start), changed Blue Iris or Windows setting (the setting's name, never its value)
  and note, what moved in the days since against the same number of days before (at most
  7, at least 2). `bidoctor compare` prints it; `bidoctor compare --at "2026-12-01 14:00"`
  does it for a time you pick. `dashboard.json` has a `changes` field.
- Camera health: a tile per camera on the dashboard (normal, warning or critical), from
  its open findings and its last 24 hours.
- How often each check opened: `bidoctor monitor status` lists the checks that opened
  most in the last 30 days, with the days they were open and how many are muted now
  (`usage` in `monitor status --json`), and the app's Findings page shows the same. A
  check that keeps opening or is usually muted is the next to loosen or retire.
- A "Was this finding wrong?" link on every finding in the reports and the app, to the
  issue form; it carries only the check's ID.
- TRD-007: Blue Iris crashes follow the same thing (3 or more unplanned crashes: an event
  or a condition such as a graphics driver reset, a busy GPU or high memory in the 30
  minutes before them, much more often than at other times). TRD-008: the same for a
  camera's bursts of stream losses (its own link, other cameras dropping, Blue Iris's
  load). `analysis/precursors.py`; timing, not proof.
- TRD-006: things got worse after a Blue Iris update (at least 2 series worse and more
  worse than better, or more crashes), from the same comparison.

### Documentation
- A review of every page against the code: SECURITY.md describes the app's local web server
  (it said 0.1 and 0.2 run none) and how it is secured; the README, the docs index,
  CONTRIBUTING (code layout, tests, and the rule to keep the docs current), settings, the
  Blue Iris user page (the longer login waits), formats (all coverage inputs, new key
  forms), privacy, the best-practice checklist (what is built since 0.5, and the 0.6
  analysis), the roadmap and the older design pages are up to date. A design page for the
  0.6 analysis is new, and the dashboard screenshots show the Camera health row.
### Fixed
- The monitor asked which checks could not look after it had closed its store, so API-005,
  STO-005, SYS-007 and the Trends checks were always "Not checked" there and their findings
  were held open instead of resolving. They are now asked while the store is open.
- The monitor's 15-minute checks took 20 seconds or more: they read the Windows settings
  (about 15 seconds of PowerShell) every time, and TRD-007 and TRD-008 read 28 days of
  per-minute samples every time. The settings are read once an hour, and so are those
  samples.
- From the review of 0.6 (fixed before release): TRD-002, TRD-004 and TRD-005 judge "the last
  7 days" up to the day the data ends, so a removed camera or a stopped monitor no longer
  keeps a finding alive from old data; stream losses a day (TRD-003, the trend table) count a
  day only with 12 hours of pings and leave out the day in progress; a Blue Iris start after
  a crash counts as a start (TRD-001, TRD-006, What changed); TRD-007 and TRD-008 use the
  period actually recorded and read their candidates once per run; TRD-004, TRD-005 and
  TRD-001 are "Not checked" without the Blue Iris data, AI times or 3 days of history they
  need; TRD-006 and `compare` leave out crashes during a planned shutdown and do not count
  Blue Iris's own memory falling after a restart as better; AI check times can appear in What
  changed; the usage counts include findings open before the period and leave out retired
  checks.
## [0.5.0] - 2026-12-12
### Added
- SEC-007: Blue Iris banned an address on this PC or the local network (remote access
  and UI3 stop until Blue Iris restarts). From "Banning [...]" log lines; the address
  is never kept. The wording is from user reports, not yet seen on the test PC.
- SYS-005: Blue Iris 5 still installed next to Blue Iris 6 (folder, services, firewall
  rules, scheduled tasks, startup entries); medium when its service starts with Windows.
- SYS-006: Blue Iris not running as a Windows service, or the service not set to start
  automatically or (after crashes) to restart.
- SYS-007: the bi-doctor monitor not recording (nothing for 30 minutes) or one of its
  sources failing for an hour or more.
- API-005: Blue Iris's web server stopped answering while Blue Iris kept running (from
  the monitor; `web_unreachable` and `web_back` events, also on the dashboard timeline).
- STO-005: a drive that will fill before Blue Iris's folder limits are reached, with the
  days left at the last week's rate, and folders that keep less than their age limit.
- AI-003: Blue Iris's AI lost the graphics processor and fell back to the processor
  (log lines "GPU lost" and "unavailable, using CPU"; a "GPU lost" line is needed);
  medium until Blue Iris restarts.
- DB-002: the nightly database compaction took a minute or more, or never finished
  (log `DBCompact: started` and `DBCompact: OK`; `max_seconds`, `high_seconds`).
- AI-004: Blue Iris's AI server did not respond (log `AI: not responding`), naming the
  server and how often it came online when the log has lines like `CodeProject.AI: is
  online`.
- STO-006: gaps in a camera's recording where Blue Iris cuts it at its size limit
  ("Combine or cut video each"), measured from the recording files over 7 days
  (`gap_seconds`, `min_gaps`). Cuts without a gap, as on the test PC, are not reported.
  Folders whose listing stopped early are left out.
- DB-003: a storage folder holding more recordings than Blue Iris counts for it (files
  not in its database), from the folder listing against Blue Iris's own figure
  (`min_gb`, `min_pct`).
- The scan lists the recording files in Blue Iris's storage folders (names, sizes and
  times; no file is opened) for STO-006 and DB-003, at most 300,000 files a folder and 2
  minutes in all; the monitor every 6 hours. See [privacy](docs/privacy.md).
- `findings.json`: the live `api.status` also has Blue Iris's `folders` and `disks`
  figures (names, sizes, ages), which DB-003 uses.
### Changed
- AI-002 no longer counts `AI: not responding`; that is AI-004's.
- NET-001 has a lower limit for cameras tagged as wired (1 stream loss a day,
  `wired_losses_per_day`), with advice about the cable, switch port and power over
  Ethernet. It takes over NET-005, which is retired: a mute for one camera's NET-005
  finding moves to that camera's NET-001 finding (`"moved_from": "NET-005"`) and still
  covers only the old case, so a camera that starts dropping heavily shows again.
- NET-006 (Wi-Fi cameras drop far more than wired ones) is retired and becomes a summary
  line at the top of the scan report (`summary` in `findings.json`). The scan and daily
  reports also say when every camera lost its stream at the same moment, which points at
  the PC or its own network connection (`same_moment_losses` in `daily.json`).
- API-004 is now "Blue Iris refuses the saved login": only a saved user name or
  password that Blue Iris refuses. A web server that did not answer is the reason shown
  under Not checked for the live checks (API-001, API-002) instead of a finding.
- SEC-002 is judged on the network the PC is on now: medium when Windows treats it as
  Public and a rule lets Blue Iris in, nothing on a Private network, and a new case when
  the network is Public and no rule lets Blue Iris in (phones and UI3 may not reach it).
  The scan reads the network's type (Public, Private, Domain), never its name. Only
  the PC's own network cards count (not a VPN or virtual adapter); the blocked case
  needs readable firewall rules and the firewall on for Public networks.
- SEC-003: Remote Desktop listening is info (Intel AMT stays medium).
- STO-002 (recordings on the Windows drive) is info, and low when that drive is 85%
  full or more (`full_pct`).
- NET-003 (latency and packet loss) is judged on the monitor's last 7 days of pings
  when there are any: a device is reported when it was poor for at least 7 of the last
  168 hours (`poor_hours_per_week`; scaled down for less history, at least 3), with
  its worst hour and whether the last 3 days
  were better or worse. One bad minute in the scan's test no longer decides it; without
  the monitor the test is used as before.
- SYS-001 also reports when Blue Iris's location is more than 50 km (`max_km`) from the
  location given in `bidoctor setup`.
### Fixed
- From the review of 0.5 (fixed before release): API-005 no longer joins two outages
  into one after a monitor restart (an outage ends when Blue Iris answers again);
  API-005 and STO-005 are "Not checked" without the monitor's Blue Iris data; SYS-006
  does not call Blue Iris a program when the service could not be read, and does not
  judge recovery actions it could not read; SEC-007 keeps only known ban reasons; the
  "every camera at the same moment" line leaves out the minutes around a Blue Iris
  start.
- `bidoctor scan` said API-005, STO-005 and SYS-007 were not checked ("the monitor is not
  installed") on a PC with the monitor, and `scan --json` reported them as not evaluated.
  The checks themselves ran; the summary was printed after the monitor's data was closed.
  The report (`findings.json`, `findings.html`) was right.
## [0.4.1] - 2026-12-12
### Fixed
- The monitor's timing (when each source is read, when data is written, the status
  file) follows a steady clock, so Windows setting the clock back no longer stalls
  collection for the size of the change. Readings keep the clock's time; a change of
  more than 30 seconds is recorded (`clock_jump`) and shown on the dashboard timeline.
- The per-minute samples waiting for their 5-minute batch are written at once after a
  Blue Iris crash or stop, an unexpected or planned shutdown, a hardware error, a
  graphics driver reset, low memory or a disk error, so a power loss or blue screen
  right after it no longer loses those minutes.
- Opening the store to read it (dashboard, app, status, reports) no longer runs SQLite's
  integrity check over the whole file; the monitor still checks it when it starts. A
  damaged page found while reading gives a clear message.
- A saved Blue Iris login that keeps failing waits 15 minutes, then 1 hour, 4 hours and
  at most a day between tries, instead of retrying every 15 minutes for ever (which can
  get this PC's address banned by Blue Iris). `bidoctor set-credentials` or a working
  login starts over; the message says when the next try is.
### Changed
- The app and the dashboard allow only their own scripts, by hash, instead of any
  inline script.
- bi-doctor needs Python 3.14 (what the installer has always installed).
## [0.4.0] - 2026-12-12
### Added
- The bi-doctor app: Start menu > bi-doctor opens bi-doctor in your
  browser, with the monitor's status, the dashboard (updated every 5 minutes), the
  findings with their details, the scan, daily and crash reports, Run scan with its
  progress, setup (camera tags, ZIP code, clock) and notes. It runs
  a local server on 127.0.0.1 only while the app is open (it stops 20 minutes after its
  window was last used), opened with a one-time link; see `docs/design/0.4-app.md`.
### Changed
- Start menu: **bi-doctor** (the app), **Set Blue Iris user** and **Uninstall bi-doctor**.
  The app replaces Run scan, Open latest report, Open dashboard, Run setup, Monitor
  status and Add note; `install.ps1 -ClassicShortcuts` adds them back (remembered for
  upgrades).
- A first install asks the setup questions in the installer's window, ending with the
  offer of the background monitor (`-NoSetup` skips them).
## [0.3.0] - 2026-12-09
### Added
- Dashboard (`bidoctor dashboard`, Start menu > bi-doctor > Open dashboard): one page in
  the browser, made on request from the monitor's store (read only), with graphs over
  24 hours, 7 days and 30 days (`--days` up to 365): each camera's frame rate, bitrate,
  ping loss and ping time with stream losses and outages; the router and internet;
  Blue Iris's CPU, memory, handles and graphics processor use; the PC's committed
  memory against its limit; AI check times; the findings seen in a chosen period (the
  last hour to 30 days: open or resolved, when each started and was last seen, and how
  often it came back); and losses by hour of the day. One time axis and cursor for
  every chart, drag to zoom, an Expand button that shows a chart large (with its own
  range buttons; Esc closes), units, legends and an explanation on each chart, summary
  figures, and a timeline of crashes, starts, settings changes, notes, findings and
  Blue Iris database errors (DB-001, one mark per burst). Gaps in the record are shown
  as gaps. No web server and nothing loaded from elsewhere: the page is a file with its
  data inside, also saved as `dashboard.json` (format in `docs/formats.md`).
- Gauges on the dashboard's "At a glance": committed memory, RAM, Blue Iris CPU, the
  graphics processor (average over the period shown, with a tick at the peak) and each
  recording drive (space used). The monitor now also records each drive's size from Blue
  Iris for the drive gauge.
- Dark mode: the dashboard and the reports follow Windows's light or dark setting, and the
  dashboard has an Auto / ☀️ / 🌙 switch (kept in the browser).
- A 12-hour clock (2:05 PM) as an alternative to the default 24-hour clock: the `clock`
  setting in `config.json`, asked by `bidoctor setup`. It applies to the reports,
  findings and the dashboard, which also has a 24 h / 12 h switch. Files meant for
  programs keep 24 hours.
### Changed
- `bidoctor setup` asks for the PC's US ZIP code instead of its latitude and longitude
  (still accepted outside the US). The ZIP code is looked up in a list shipped with
  bi-doctor (US Census Bureau ZCTA gazetteer 2024, public domain, about 1 km), not online.
- Times are shown in the PC's local time everywhere: the scan report's header, crash and
  Windows shutdown times in STB-002 and STB-003, and `bidoctor discover` used UTC. The
  dashboard embeds the Blue Iris PC's time zone, so a copy opened on another PC still
  shows that PC's local time.
### Fixed
- Start menu > Open dashboard and Open latest report no longer leave a terminal window
  waiting for Enter: they run without a console window and show any error in a message box.

## [0.2.0] - 2026-12-01
### Added
- Documentation for a public audience: a new README (what a finding looks like, the
  checks by area, what the monitor costs, the roadmap at a glance), a documentation
  index (`docs/README.md`) and a list of every check (`docs/rules/README.md`, generated
  by `tools/rules_index.py`; a test keeps it up to date).
- The monitor records the PC's memory every 15 seconds: RAM in use, committed memory
  and the commit limit (RAM plus page file; Windows raises it by growing a system-managed
  page file). Crash pages chart it and say so when memory was 90% committed or more in
  the 5 minutes before a crash; the daily report has a memory section.
- `bidoctor note --time "2026-11-22 21:03"` records a note for a change made earlier.
- Daily report: shortly after 00:05 the monitor writes `reports\daily\<date>\daily.html`
  and `daily.json` for the day before: per camera stream losses, reconnects, time
  offline, frame rate, bitrate, link quality and AI check times; router and internet;
  crashes (with links to their pages), Blue Iris starts, decoder, database and AI
  errors; Windows hardware and driver events; storage folders against their limits;
  settings changes, notes, and findings opened and resolved. `bidoctor report daily
  [--date YYYY-MM-DD | today]` builds one on request. Kept for a year.
- STB-001 and STB-002 after a Blue Iris update: crashes are judged on the running
  version from its first start, with the old version's count as evidence. With no
  crash since the update, STB-001 drops to low and is resolved after 3 days, or twice
  the usual gap between crashes before the update if longer.
- Crash pages: about 12 minutes after each Blue Iris crash, the monitor writes
  `reports\crashes\<time>\crash.html` and `crash.json`: a timeline from 30 minutes
  before to 5 minutes after (pings, port checks, frame rate, bitrate, reconnect
  attempts, AI check times, Blue Iris CPU, memory, handles and GPU use, events,
  settings changes and notes), and "Just before the crash": which cameras lost their
  stream or reconnected and how many seconds before, the last AI check, Windows
  hardware and driver events. Crashes during a Windows shutdown get no page. Pages
  are kept for a year, at most 500. `bidoctor report crash [--latest | --time ...]`
  builds and opens one on request.
- `bidoctor note "text"` (and the Add note shortcut) puts a timestamped note on the
  monitor's timeline; notes appear on crash pages.
- Findings over time: every 15 minutes the monitor runs the scan's checks on its own
  data (the last 15 minutes of pings instead of a network test, and its open Blue
  Iris API session instead of a new login) and tracks each finding: open when first
  seen, still open while it keeps appearing, resolved after 24 hours unseen, open
  again if it comes back. Muted findings are tracked too. `bidoctor monitor status`
  lists the open findings with when they were first and last seen, and those
  resolved in the last 7 days. The monitor's store moves to version 2 (upgraded
  automatically).
- The monitor runs in the background: `bidoctor monitor install` (asks first; `--yes`
  skips the question) creates a scheduled task that runs as SYSTEM at below-normal
  priority, starts with Windows and restarts the monitor within 5 minutes if it
  stops. `bidoctor setup` ends by offering it (default no). `bidoctor monitor
  uninstall` stops the monitor cleanly and removes the task; the data is kept.
  `monitor status` shows whether the task is installed and the account the monitor
  runs as. Upgrades stop the monitor and start it again; the uninstaller stops it
  before removing the task.
- The monitor's collectors (`bidoctor monitor run [--minutes N]`, `bidoctor
  monitor status [--json]`): ping and port checks of each camera (every second by
  default), the Blue Iris API (frame rates, bitrates, cameras down, disks and
  folders), the Blue Iris log (followed as it grows), Windows events, the Blue
  Iris process and GPU counters, and settings snapshots with differences. Each
  collector backs off (1, 2, 5, 15 minutes) when it fails; one thread writes to
  the store; a heartbeat file and a lock stop two monitors running at once. A
  soak test in CI checks that memory, handles and threads stay flat.
- The monitor's data store (`bidoctor.monitor.store`): SQLite in
  WAL mode with a store version; per-minute summaries, hourly roll-ups and
  retention; events, notes and settings snapshots; a damaged file is moved aside,
  a newer one is never written, and below 1 GB free only events are kept.
  `tools/monitor_size.py` measures it: 58 bytes a row, about 153 MB for 30 days on
  an 8-camera system.
- The installed build is identifiable: `bidoctor --version` and `bidoctor
  selftest` show the commit it was built from (for example `0.1.0 (build 6a39730,
  2026-11-22)`, with `+changes` if it included uncommitted changes), and
  `findings.json` records it as `bi_doctor_build`.
- Checks from the Blue Iris log, in the formats documented in
  `docs/design/research-0.2.md`:
  - STB-007 "Blue Iris crashes soon after a camera's stream drops": per camera,
    crashes within 10 s after its stream loss or reconnect, compared with
    chance. Reconnects in the first 2 minutes after Blue Iris starts are ignored.
  - LOG-001 "Blue Iris reported decoder or recording errors" (hardware decoding
    failures, hung decoders, clip write errors, out of memory). Recordings cut
    short by a crash ("possibly corrupt" just after Blue Iris starts) are not
    counted.
  - DB-001 "Blue Iris could not write to its database".
  - SEC-006 "Failed logins to the Blue Iris web server", counted as this PC, local
    network or outside. Addresses and user names are not shown or stored.
  - AI-001 "AI is slow to check alerts" and AI-002 "Blue Iris's AI reported
    errors", for the built-in AI only. The old remote-AI settings are ignored.
- STB-006 "Windows reported hardware errors or graphics driver resets": the
  Windows data script also reads the System log for the last 30 days (WHEA
  hardware errors, Display 4101 driver resets, disk and storage driver errors),
  and the check says how many came shortly before a Blue Iris crash.
- Rules settings (`docs/settings.md`): `bidoctor mute <key or ID>` (with `--days`,
  `--until`, `--reason`) and `bidoctor unmute`; `bidoctor rules off|on <ID>`;
  `bidoctor rules set <ID> <name> <value>` and `rules reset`; `bidoctor rules
  --thresholds` shows each check's thresholds. Stored in a new `rules` section of
  `config.json`.
- Muted findings stay in the report, greyed out in a "muted" section, and are not
  counted. Every finding in the report shows its key and the command to mute it.
- Thresholds for NET-001, NET-003, API-002, CAM-003 and STO-001. API-002 and
  NET-005 follow NET-003's and NET-001's limits, so related checks agree.
- Scan notes list checks that are turned off, and `rules` entries that do
  nothing (unknown checks, thresholds a check does not have).
- `docs/design/blue-iris-api-fields.md`: what a limited Blue Iris user can read
  through the JSON API, measured on Blue Iris 6. `camconfig`, `sysconfig` and
  `log` need an administrator; `status.disks` confirms Blue Iris's
  over-allocation formula. `BPS` is bytes per second (checked against retention).
- `docs/design/research-0.2.md`: what one Blue Iris 6 system shows (log formats,
  registry values, counters, crash timing).
- `docs/best-practice.md`: the checklist planned for the 0.4 analyzer, each item
  marked built, verified, needs evidence or not possible.
- `docs/design/0.2-monitor.md` updated with the research: more metrics (bitrate,
  AI check times, GPU use), a `series` table so per-minute rows stay small, new
  log and System-log events, and a "just before the crash" section for crash
  pages.
### Changed
- NET-007 "Stream losses happen at certain times of day" replaces NET-002 (which only
  tested for daylight; its ID is retired, see `docs/rules/RETIRED.md`). It finds any
  daily pattern in a camera's stream losses and describes its shape: a block of hours,
  sharp start and stop times, spikes at fixed hours, whether it follows dawn and dusk,
  and which other cameras share the same hours. The advice follows the shape
  (bitrate and signal for daylight; something on a timer for a block at set hours;
  scheduled reboots or backups for spikes; the shared access point when several
  cameras share it). It works without a location, leaving out only the daylight
  comparison. Mutes and settings for NET-002 no longer apply, and the scan notes say
  so.
- The monitor writes far less to disk: the store (version 3, upgraded automatically)
  keys samples by time first, so each minute's rows are appended instead of touching a
  page per series; per-minute samples are written every 5 minutes (events still within
  10 seconds); the status file is written once a minute. If the monitor is ended
  without a clean stop, up to 5 minutes of per-minute samples can be lost.
### Fixed
- API-002 compares a camera's frame rate with what it usually sends (the monitor's
  last 7 days), not with Blue Iris's max frame rate, the highest rate Blue Iris has
  ever seen, which it never lowers. Cameras set to 15 fps and steady at 15 were
  reported because Blue Iris had once seen 30. The usual rate is the 90th percentile
  of the last 3 days, so a deliberate change becomes usual in about 3 days. "Now" is
  the median of the last 15 minutes (at least 5 of them), not one poll. The low form is now "Camera sends fewer frames than usual".
  Without the monitor, a camera is reported only when its rate is low and its link
  is poor right now. `bidoctor scan` reads the monitor's history (read-only) when the
  monitor is installed.
- Checks that had nothing they could read now say so instead of looking clear. If the
  Blue Iris log shows no AI activity in 30 days, AI-001 and AI-002 are listed as not
  checked (AI is off, or a separate AI server is used, which bi-doctor does not watch
  yet). If the log has plenty of lines from the cameras but almost none in a form
  bi-doctor knows (another version's or language's wording), the checks that count
  stream losses (NET-001, NET-005, NET-006, NET-007, CAM-003, STB-007, AI-001) are
  listed as not checked. `findings.json` coverage gains the inputs `camera_log` and
  `ai_log`.
- Live camera data: each API command is checked on its own (a failed `status` keeps the
  camera list and the reverse); answers of the wrong shape are failures, not empty data;
  missing, null, zero and non-finite values stay distinct. `findings.json` gains a
  `coverage` section (what could not be checked, and each camera as healthy, no signal,
  paused or not observed), shown in the scan's output and report too. In the monitor, a
  check that could not look (no log, no camera list, a camera not observed) holds its
  findings open with the reason, shown in `monitor status`; a finding resolves only after
  24 hours of checks that could look and did not see it. Store version 4.
- The monitor's Blue Iris log reader keeps which occurrence of the repeated hour it is
  in when daylight saving ends across a restart, so a reboot inside that hour no
  longer dates the rest of it an hour early.
- The monitor's Blue Iris log reader: at the month change it reads the old file to its
  end before moving on (a backlog larger than one read was cut short); a file replaced
  under the same name is noticed by its identity, not only by shrinking; the header is read
  without loading the whole file; in UTF-16 logs a line ends only on a character boundary;
  the hour repeated when daylight saving ends gets the right times; and possible gaps
  (file replaced or gone, a line too long to read) are recorded as `log_gap` events.
  Events read are stored before the read position is saved.
- STB-007 judges crashes after a Blue Iris update on the new version only, like STB-001
  and STB-002.
- Crash pages: the moments before a crash keep the log's stream losses, reconnects and
  failed connections apart from the web API's no-signal counts. Each API count carries the
  poll window it was seen in (`from`/`to` on `no_signal_count` events), and the page says
  when that window ends after the crash, so a camera that dropped because Blue Iris died is
  not shown as a cause. The summary counts every event before the table is cut to the
  events nearest the crash, and a crash with no memory samples says so instead of
  reporting low memory.
- Camera outages in the monitor: a camera counts as down only after a minute of looks that
  all showed no signal, with no gap over 45 seconds between them, so failed polls or a camera
  missing from the list no longer add up to an outage. Elapsed time comes from the monotonic
  clock. Pausing or disabling a down camera ends the outage (`camera_down_ended`) instead
  of reporting it back up; a recovery after a gap says how long the camera was not watched.
  A Blue Iris restart (smaller uptime or a new version) resets the no-signal baseline, also
  across monitor restarts.
- CAM-003 reads the watchdog timeout of Blue Iris's active profile. Blue Iris can
  keep watchdog settings per profile (`Watchdog\1` to `\7`), and they win over the
  camera's general ones. Seen live: general timeout 10, every profile 30, Blue Iris
  showing 30, and CAM-003 reporting 10. The active profile comes from the web API;
  without it, profile 1 is assumed.
- API-001 no longer reports a camera that Blue Iris is reconnecting. When a camera
  shows no signal, the scan asks again every 15 seconds for up to 60 seconds and
  reports it only if it is still down. A camera that comes back is mentioned in
  the scan notes. (Seen live: a camera that drops for about 30 seconds every hour
  was reported as high because the scan looked during one of those gaps.)
- API-002 uses only the scan's ping test to decide that a camera is "losing
  frames". Blue Iris's no-signal count since it started counts dropouts, which
  NET-001 already reports; it is now shown as context only. (Seen live: the same
  hourly-dropout camera, steady at 15 fps, was reported as medium "losing
  frames".)
- The monitor's Windows settings snapshot no longer records values that change by
  themselves: the page file's current size and the commit limit (a system-managed page
  file grows on its own), the last boot time (boots are events), and the display adapter
  Windows adds during a Remote Desktop session. On the test PC these made 9 false
  "settings changed" entries in one evening.
- `install.cmd` and `uninstall.cmd` work when started from PowerShell 7. Windows
  PowerShell 5.1 inherited PowerShell 7's module path and could not load its own
  commands (`Get-FileHash` "not recognized"); the launchers now clear it, and the
  scripts reset it to the machine's module path when run under Windows PowerShell.
### Security
- `install.cmd` and `uninstall.cmd` start Windows PowerShell by its full path. Started by
  name, `cmd` looks in the current folder first, which is the unzipped download, so a
  `powershell.exe` placed next to the installer would have run with administrator rights.
- The Blue Iris web API client sends only the two read-only diagnostic commands (`camlist`,
  `status`) with no extra parameters, refuses redirects, and serialises login attempts
  between the scan and the monitor so the two-refusal limit holds.
- Windows programs (PowerShell, wevtutil, Explorer) are started by their full path in the
  Windows folder, never found through the current folder or PATH. Crash events count only
  from Windows' own crash reporter (`Application Error`), which a standard user cannot
  write as. The login-guard file is written atomically, a report is never copied into a
  folder that is a link, and the process counters use limited query rights only. The
  personal-data scan also catches credentials in URLs and user profile paths, and a real
  address in brackets is no longer mistaken for a version number.
- The installer accepts only the exact python.org package it was built for: its SHA-256
  is pinned (and was checked against the hash NuGet publishes). The package is downloaded
  and unpacked in a staging folder inside the program folder instead of the user's temp
  folder, entries that would land outside the target folder are refused, TLS 1.2 or later
  is required and the signer must be exactly the Python Software Foundation. The
  development setup uses the same code.
- Releases: GitHub Actions are pinned to full commit SHAs; the release is built in a
  read-only job and only a separate job can create the draft; the tag must be on main;
  the draft lists the SHA-256 of each file; public releases get a build provenance
  attestation. The release zip's personal-data scan also looks inside the wheel.
  Dependabot proposes updates to the pinned actions and development dependencies.
- The installer refuses a data folder (or a non-default program folder) that someone
  other than an administrator created, and refuses links (junctions) inside it; new
  folders are created already restricted, and files below them inherit the restricted
  permissions again. A program folder outside Program Files is locked down before
  anything is copied into it.
- The `bidoctor` command and the monitor's scheduled task run Python in isolated mode
  (`-I`), so neither imports code from the current folder; the task's working folder is
  the program folder. The task's Python and data folder come from the install itself,
  never from environment variables, and the command always sets its data folder.
  Upgrades re-create the task with these settings.
- Camera stream paths are stored and shown without credentials (`user=`, `pwd=`,
  `user:password@` and similar become `<redacted>`).
- The Blue Iris web API client talks only to this PC and never through a proxy.
- The Blue Iris log is split on newlines only (other line separators in a login line
  can no longer start a forged line), messages are cut to 1,000 characters before any
  pattern sees them, a line longer than a whole read is skipped instead of stopping the
  reader, and web logins are counted per minute instead of stored one by one.
## [0.1.0] - 2026-11-21

First release: a one-off scan of a Blue Iris PC with 32 checks, an HTML and JSON
report, and optional live checks through the Blue Iris web API.

### Added
- Project skeleton, CI on Windows, and personal-data guards (pre-commit hook,
  commit-message check, CI scan, release scan).
- Installer (`install.cmd` / `install.ps1`): private signature-checked Python,
  hash-pinned dependencies, data folder restricted to SYSTEM and Administrators,
  `bidoctor` command, Start menu shortcuts. Re-running upgrades in place.
- Uninstaller that keeps data unless `-RemoveData` is given.
- `bidoctor selftest` and the `--pause` / `--pause-on-error` options for shortcuts.
- Release build script producing a zip and `SHA256SUMS`, scanned for personal data.
- Blue Iris discovery from the registry (cameras, streams, watchdog, storage, web
  server, location) and a log reader that detects the regional date format.
- Crash, service-restart, shutdown and low-memory history from the Windows event
  logs, with crashes during a Windows restart marked as planned.
- Windows facts for the rules: page file, power plan, disks, Defender exclusions,
  firewall rules, listening ports, network adapters, time zone.
- `bidoctor scan` with 28 rules across camera setup, network, stability, storage,
  security and system, a 60-second ping and port test, and an HTML/JSON report.
- `bidoctor setup` (camera Wi-Fi/wired tags and location), `bidoctor open`,
  `bidoctor rules` and `bidoctor discover [--system]`.
- `bidoctor set-credentials` (Blue Iris user saved with Windows DPAPI, password
  typed at a hidden prompt) and `bidoctor api-probe`. Scans use the Blue Iris JSON
  API when a user is saved, with 4 live-status rules (API-001..004). Logins stop
  after two failures and wait 15 minutes to avoid a Blue Iris ban.
- Start menu shortcut "Set Blue Iris user".
- API-002 separates frames lost on an unstable link (medium) from a camera that
  steadily sends fewer frames than Blue Iris has seen from it (low). Only live evidence
  (no-signal events since Blue Iris started, the scan's ping test) decides; the
  30-day log history is shown as context only.

- `docs/formats.md`: the stable formats and how they are versioned.
- A documentation page for every check (`docs/rules/`), with what it checks and the
  exact thresholds, why it matters and how to fix it; a test keeps them complete.
- README rewritten around installing and using the Start menu shortcuts;
  `docs/privacy.md` describes what bi-doctor reads and stores.
- Release workflow: a version tag builds the zip and `SHA256SUMS` (checked for
  personal data) and creates a draft GitHub release for review.
- Issue templates for bugs and wrong findings, reminding reporters not to paste
  personal details.
- `docs/design/0.2-monitor.md`: draft design for the 0.2 monitor.
- Monitor settings in `config.json`: `monitor_ping_seconds` (default 1, range
  1–60) and `retention_days` (default 30, range 7–365; it was 90 before and unused).

### Changed formats
- `findings.json` now has `schema` and `schema_version` (1), and every finding has a
  stable `key` (rule ID plus subject key, e.g. `NET-001@camera:pool`).
- `config.json` now has `config_version` (1). Camera Wi-Fi/wired tags are stored by
  Blue Iris short name; older files keyed by display name are still read and are
  moved over by `bidoctor setup`.
- A damaged `config.json` now stops with a message instead of being replaced with
  defaults. A file from a newer bi-doctor is never overwritten.

### Tests
- Every check runs against 16 kinds of missing, failed or oddly shaped data, and
  must report no rule errors.
- Daylight saving: log times on both sides of a clock change land on the right side
  of dawn and dusk; crash times stay in UTC.
- API client: an expired session triggers exactly one new login; timeouts, HTTP
  errors, non-JSON answers and a damaged login-guard file are handled; snapshots
  always log out. Ping handles are always closed.
- CI: a password saved by an administrator is read back by a scheduled task running
  as SYSTEM, still loads after an upgrade, and is removed by `-RemoveData`.
- Windows data script (Pester): gateway choice with a disconnected adapter holding a
  stale route, APIPA-only adapters, two active adapters, on-link routes and no
  route; power settings parsing; TCP/UDP firewall rules; and a run of the whole
  script on the CI machine.
- Report: camera names, log text and error messages cannot become markup or
  script; documentation links must be `https://`.
- Log files in UTF-8 (with and without BOM), UTF-16 LE/BE and Windows-1252, with
  accented and non-Latin camera names; files across a year boundary.
- Blue Iris 5 registry differences (synthetic data), HTTP-only, disabled,
  local and address-less cameras in the network test.

- Command line: exit codes for every command (0, 1, 2, 130), one-line errors
  instead of tracebacks, the administrator hint, a damaged config left untouched,
  and the `--pause` / `--pause-on-error` behaviour of the Start menu shortcuts.
- Performance budget: a scan of 16 cameras with 30 days of logs (144,000 lines)
  must finish within 2 minutes and use under 300 MB (measured: 28 s, 32 MB peak,
  with coverage and memory tracing on).
- Coverage is measured in CI (`pytest-cov`, hash-pinned) with a floor of 85%
  (currently 86%).

### Changed
- README: Blue Iris 5 is described as tested with synthetic data only.
- Checks reviewed against the Blue Iris 6 user guide:
  - API-002 compares with the camera's max frame rate, which for a network camera
    is the highest rate Blue Iris has seen, not a setting. Wording and advice now
    say so; the low form is titled "Camera sends fewer frames than Blue Iris has
    seen from it".
  - CAM-002 reports cameras over 2 MP, as the guide recommends, so 1080p cameras
    without a sub stream are no longer reported.
  - SYS-003 asks for the exclusions the guide lists: the `BlueIris.exe` process,
    the database folder and the storage folders. The program folder is no longer
    required. The database folder is read from the registry (`clips\db`).
  - STB-005 suggests 10 dumps (was 3), as the guide does.
  - STO-001's page explains how it differs from Blue Iris's own over-allocation
    warning.

### Fixed
- The Blue Iris API client now logs in again once when its session expires,
  instead of failing every call until restarted.
- Windows data in an unexpected shape (for example a list where a section is
  expected) is ignored instead of making a check fail.
- NET-002 uses each day's own UTC offset when working out the expected daylight
  share, so a daylight-saving change in the window does not skew it.
- The router address came from a stale default route on a disconnected adapter.
  bi-doctor now uses only connected adapters with a real IPv4 address.
- A router that ignores pings while the internet answers is reported as info,
  not high.
- Cameras that answer on their HTTP port but not RTSP no longer fail the port check.
- Firewall evidence no longer repeats a rule that exists for both TCP and UDP.
