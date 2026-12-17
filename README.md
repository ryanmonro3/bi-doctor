<div align="center">

# 🩺 bi-doctor

**Find out why your Blue Iris PC drops cameras, misses recordings or crashes.**

Diagnostics and background monitoring for [Blue Iris](https://blueirissoftware.com/)
video surveillance PCs on Windows. Read-only, local, open source.

[![CI](https://github.com/ryanmonro3/bi-doctor/actions/workflows/ci.yml/badge.svg)](https://github.com/ryanmonro3/bi-doctor/actions/workflows/ci.yml)
![Windows 10 | 11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows)
![Blue Iris 6](https://img.shields.io/badge/Blue%20Iris-6-2E86C1)
![Python 3.14](https://img.shields.io/badge/Python-3.14%20(bundled)-3776AB?logo=python&logoColor=white)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

[Install](#-install) · [What it checks](#-what-it-checks) · [The monitor](#-the-monitor) ·
[Privacy](docs/privacy.md) · [Roadmap](ROADMAP.md) · [Docs](docs/README.md)

</div>

---

When a camera goes black or a recording has a gap, the cause can be in three places:
**Blue Iris itself**, the **Windows PC** it runs on, or the **network and the
cameras**. bi-doctor gathers the evidence from all three and tells you which one it
is, what it found and what to do about it.

- **🔍 Scan:** reads your Blue Iris settings and logs, Windows' crash history and
  settings, tests the network to every camera, and gives you a report of findings.
  Each finding comes with the evidence and the fix.
- **📈 Monitor**: runs in the background and keeps a record of camera,
  network, memory and Blue Iris health. When Blue Iris crashes, you get a page
  showing the half hour before it. Every night, a daily report.

> [!IMPORTANT]
> **bi-doctor only reads.** It never changes Blue Iris, Windows or camera settings,
> never logs in to your cameras, and sends nothing anywhere.

> [!NOTE]
> **Status:** 0.6 is released (0.6.1 is the latest): the scan, the monitor, the dashboard and the bi-doctor
> app, with 56 checks and trends over time. Next: a share-safe export (0.7). See the
> [roadmap](ROADMAP.md).

## ✨ What a finding looks like

Every finding says what is wrong, shows the evidence, and says what to do. For example:

```text
[MEDIUM] Blue Iris crashes soon after a camera's stream drops (Garage)
  31 of 140 Blue Iris crashes in the last 30 days came within 10 seconds after
  Garage lost its stream or reconnected. That is 9 times more than chance would
  give. This shows timing, not proof, but it points to Blue Iris failing while it
  handles this camera's dropouts.
  Evidence
   - The 10 seconds after this camera's dropouts and reconnects make up 0.8% of the
     time, so by chance about 3.4 crashes would fall in them
   - Delay from the dropout to the crash: median 4 s, from 1 to 9 s
   - After a stream loss: 22; after a reconnect: 9
  What to do
   - To test it, disable this camera in Blue Iris for a day or two and compare the
     number of crashes (STB-001). Turn it back on afterwards.
   - Make the camera drop less often: see the NET-001 and NET-003 findings for it.
  Key STB-007@camera:garage · to mute: bidoctor mute STB-007@camera:garage
```

*(Camera names and numbers are made up for this example.)*

The report opens in your browser. Findings you have dealt with can be muted, and
every check can be turned off or tuned ([settings](docs/settings.md)).

## 🚀 Install

1. Download the latest `bi-doctor-<version>.zip` from
   [Releases](https://github.com/ryanmonro3/bi-doctor/releases). If you like, check it
   against the SHA-256 in the release notes: `Get-FileHash .\bi-doctor-<version>.zip -Algorithm SHA256`
2. Right-click the zip > **Properties** > tick **Unblock** if shown > **OK**, then
   extract it.
3. Double-click **install.cmd** and allow the administrator prompt.

The installer downloads a private copy of Python from python.org's official package,
checks it against the hash pinned in the installer and its signature, and installs everything in `C:\Program Files\bi-doctor`. Your
system Python, if you have one, is not touched. Running the installer again upgrades
bi-doctor and keeps your settings, data and reports.

**Requirements:** Windows 10 or 11 · Blue Iris 6 (tested on 6.0.9 and 6.1.6) · internet
access during installation. Blue Iris 5 should work but has only been tested with
synthetic data; reports from 5.x users are welcome.

## 🧭 Use

> [!NOTE]
> Since 0.4 the app does the jobs that were separate Start menu shortcuts in 0.3.0
> (listed under "The shortcuts in 0.3" below).

On a first install the installer asks the setup questions in its own window: how each
camera is connected, where the PC is, the clock, and whether to install the background
monitor. After that, everything is in **Start > All apps > bi-doctor**:

| Shortcut | What it does |
|---|---|
| 🩺 **bi-doctor** | The bi-doctor app in your browser (after the administrator prompt): the [dashboard](#-the-dashboard), the findings with what each means and how to fix it, scan, daily and crash reports, **Scan** with its progress, **Setup** (camera tags, ZIP code or location, 12- or 24-hour clock) and **Notes** for the timeline. The header always shows whether the monitor is running and what is open. |
| 👤 **Set Blue Iris user** | Optional. Saves a limited Blue Iris user so bi-doctor can also check live camera status. Kept out of the app, so the password is only ever typed in a console. See [A Blue Iris user for bi-doctor](docs/blue-iris-user.md). |
| 🗑 **Uninstall bi-doctor** | Removes the program and the monitor. Your settings, data and reports stay unless you choose to remove them. |

![The bi-doctor app: the menu, the monitor's status and the dashboard](docs/images/app.png)

The app runs a small web server on this PC only while it is open: on `127.0.0.1`, opened
with a one-time link, and it stops 20 minutes after its tab was last used. See
[privacy](docs/privacy.md#the-app).

<details>
<summary><b>The shortcuts in 0.3, and with -ClassicShortcuts</b></summary>

0.3.0 has these shortcuts instead of the app. From 0.4 the installer adds them as well
when run as `install.ps1 -ClassicShortcuts` (remembered for later upgrades).

| Shortcut | What it does |
|---|---|
| ⚙️ **Run setup** | Camera tags, ZIP code or location, clock; ends by offering to install the monitor |
| 🔍 **Run scan** | A scan in a console window |
| 📄 **Open latest report** | The last scan's report in your browser |
| 📊 **Open dashboard** | The dashboard as a page file |
| 📈 **Monitor status** | Whether the monitor is running and the open findings |
| 📝 **Add note** | A note on the monitor's timeline |

</details>

> [!TIP]
> A good routine: run a scan, fix the highest finding you can, change one thing at a
> time, and scan again a day or two later. Findings from the logs cover the last 30
> days, so they improve gradually; the network test and live checks show a change at
> once. With the monitor installed, the app's **Findings** page keeps them up to date
> for you.

## ✅ What it checks

**56 checks in nine areas**, each with its own page. See the [full list of checks](docs/rules/README.md).

| Area | Checks |
|---|---|
| 📷 **Camera setup** | Main and sub streams, watchdog timeout for the active profile, duplicate cameras |
| 🌐 **Network** | Dropouts per camera, dropouts that cluster at certain times of day, latency and packet loss, unreachable devices, a lower limit for wired cameras; a summary line when the losses are on the Wi-Fi links or every camera dropped at once |
| 💥 **Stability** | Blue Iris crashes and whether they repeat at the same place, crashes that follow a camera's stream dropping, decoder and recording errors, hardware errors and graphics driver resets, unexpected shutdowns, low memory, crash dumps |
| 💾 **Storage** | Storage limits versus drive size, recordings on the Windows drive, disk health, database write errors, days until a drive is full, folders that keep less than their age limit, slow nightly database compaction, gaps in the recording where clips are cut by size, recording files Blue Iris no longer counts |
| 🔒 **Security** | Web server exposure and HTTPS, failed web logins, firewall profiles, remote administration, out-of-date Blue Iris, a local address banned by Blue Iris |
| 🤖 **AI** | Slow alert checks and errors from Blue Iris's built-in AI, the AI losing the graphics processor, an AI server (such as CodeProject.AI) that does not respond |
| 🖥️ **System** | Location, sleep, antivirus exclusions, log saving, Blue Iris 5 leftovers, Blue Iris not running as a service, the bi-doctor monitor not recording |
| 📡 **Live status** | With a saved Blue Iris user: cameras without signal, cameras losing frames, the Blue Iris account bi-doctor uses, the web server stopping while Blue Iris runs |
| 📈 **Trends** | With the monitor: Blue Iris's memory or handles climbing; links, stream losses, frame rates and AI times that got worse over the last week; things that got worse after a Blue Iris update; what tends to come before crashes and before a camera's bursts of stream losses |

After a Blue Iris update, the crash checks judge the new version on its own, so you
can see within days whether the update helped.

A check that has nothing it can read (no Blue Iris log, no live camera list, no AI
activity, or log lines in a form bi-doctor does not know) is listed under **Not
checked** with the reason, instead of looking clear.

## 📈 The monitor

> [!NOTE]
> The monitor is optional and is installed only if you say yes.

It runs as a Windows scheduled task: as **SYSTEM** (so it works with nobody logged
in), at **below-normal priority**, starting with Windows and restarted within 5
minutes if it ever stops.

**What it costs**, measured on an 8-camera system with a 6-thread CPU (December 2026):
about **2% of one CPU core** (0.35% of the PC), **60–80 MB** of memory and about
**100 MB** on disk for 30 days of one-minute detail plus the hourly summaries. Every 15
minutes its checks use about 10 seconds of one core (the first run after a restart takes
about 25), because they read the Blue Iris log again; the Windows settings are read once
an hour.

<details>
<summary><b>What it records</b></summary>

| Source | How often | What |
|---|---|---|
| Ping and port checks | every second (adjustable) / every minute | Loss and latency to each camera, the router and the internet; whether each camera's stream port answers |
| Blue Iris web API | every 15 seconds | Frame rate and bitrate per camera, cameras going offline, Blue Iris CPU and memory, disk and folder use |
| Blue Iris log | every 10 seconds, new lines only | Stream losses, reconnects, restarts, AI check times and graphics processor losses, decoder and database errors, nightly compaction times, failed web logins (counted; addresses and user names are not kept) |
| Recording files | every 6 hours | The names, sizes and times of the files in Blue Iris's storage folders (never their content), to find gaps where clips are cut and files Blue Iris no longer counts |
| Windows events | every minute | Blue Iris crashes, hardware errors, graphics driver resets, disk errors, unexpected shutdowns |
| Blue Iris process and PC memory | every 15 seconds | Blue Iris CPU, memory, handles and GPU use; the PC's RAM and committed memory against the commit limit; how long Windows has been running |
| Settings | every 15 minutes (Windows: hourly) | Blue Iris and Windows settings, stored only when they change, with the differences |

One-minute detail is kept for 30 days (`retention_days`, 7–365) and hourly summaries
for a year, in `C:\ProgramData\bi-doctor\data`.

</details>

What you get from it:

- **💥 Crash pages.** About 12 minutes after a Blue Iris crash, a page with a timeline
  from 30 minutes before to 5 minutes after, and a **"Just before the crash"**
  section: which camera lost its stream and how many seconds before, the last AI
  check, memory, and any Windows hardware or driver event.
- **📅 Daily reports.** Every night: stream losses, frame rate, bitrate, link quality
  and AI times for each camera; crashes; errors; memory; storage against the folder
  limits; settings changes, notes, and findings opened or resolved.
- **🔁 Findings over time.** The checks run every 15 minutes on the recorded data.
  Each finding shows when it was first and last seen, and resolves on its own after
  24 hours without being seen.
- **📏 A baseline for each camera.** Frame rates are compared with what each camera
  usually sends, not with the highest rate Blue Iris has ever seen. `bidoctor scan`
  uses the same history when the monitor is installed.
- **📝 Notes.** `bidoctor note "new PoE switch"` puts your changes on the same timeline.

## 📊 The dashboard

The app's **Dashboard** (or `bidoctor dashboard`, which saves it as a page file) shows
the monitor's record in your browser:
every camera, the network, Blue Iris and the PC over the last 24 hours, 7 days or 30
days (`bidoctor dashboard --days 90` for longer).

![The dashboard's overview: figures for the period, gauges and the timeline](docs/images/dashboard-overview.png)

- **One time axis.** Hover over any chart and the cursor follows on all of them, so
  things that happen together line up. Drag across a chart to zoom in; **Expand**
  shows one chart large.
- **At a glance:** crashes, stream losses, outages and open findings for the period, how
  long the PC and Blue Iris have been up (and since when), and gauges for memory, CPU, the
  graphics processor and each recording drive. A chart under **This PC** shows the PC's
  uptime, so a restart is a drop to zero.
- **Trends** (0.6): what got better or worse in the last 7 days against the 14 before,
  for every camera, link and Blue Iris itself, with an arrow and the change. The daily
  report has the same table.
- **Camera health** (0.6): a tile per camera, normal, warning or critical, from its open
  findings and its last 24 hours (a high finding is critical; a medium finding or 10 or
  more stream losses in a day is a warning).
- **What changed** (0.6): after each Blue Iris update, changed setting or note, what
  moved in the days since against the same number of days before. `bidoctor compare`
  prints it, and `bidoctor compare --at "2026-12-01 14:00"` does it for a time you pick.
- **Timeline:** crashes, Blue Iris starts and updates, settings changes, your notes,
  findings, Windows events and Blue Iris database errors.
- **Per camera:** frame rate, bitrate, ping loss and ping time, with stream losses and
  outages marked, and which hours of the day the losses fall in.
- **Findings** seen in a period you choose, from the last hour to 30 days.
- Light or dark (follows Windows, or choose), and a 12- or 24-hour clock.

![A camera's charts in dark mode: daytime ping loss on Wi-Fi](docs/images/dashboard-cameras-dark.png)

In the app it is made from the monitor's store when you open it and every 5 minutes;
`bidoctor dashboard` saves it as a file with its data inside. Nothing is loaded
from the internet. Gaps in the record are shown as gaps, never drawn over.
The same data is saved as `dashboard.json` next to the page
([format](docs/formats.md)). It holds camera names, your notes and finding titles as
written, and the names (never the values) of settings that changed, but no addresses,
passwords or log lines. The pictures in
this README use made-up cameras.

## ⌨️ Command line

The app and the shortcuts run the `bidoctor` command, which you can also use in an administrator
terminal.

<details>
<summary><b>All commands</b></summary>

```text
bidoctor setup
bidoctor scan [--seconds 30] [--no-network] [--json]
bidoctor open
bidoctor set-credentials
bidoctor api-probe
bidoctor monitor install | status | uninstall | run
bidoctor note [text] [--time "2026-11-22 21:03"]
bidoctor report crash [--latest | --time "2026-11-22 17:41"]
bidoctor report daily [--date 2026-11-22 | today]
bidoctor dashboard [--days 90] [--no-open]
bidoctor compare [--at "2026-12-01 14:00"] [--days 30] [--json]
bidoctor app [--no-open]
bidoctor rules [off | on | set | reset]
bidoctor mute <key or ID> [--days N | --until DATE] [--reason TEXT]
bidoctor unmute <key or ID>
bidoctor discover [--system]
bidoctor selftest
```

Output formats that other tools can rely on are described in
[stable formats](docs/formats.md).

</details>

## 🔒 Privacy

bi-doctor runs entirely on your PC. It has no telemetry, no update check and no cloud
service. Its data lives in `C:\ProgramData\bi-doctor`, readable only by SYSTEM and
Administrators, and the saved Blue Iris password is encrypted with Windows DPAPI.
[Privacy](docs/privacy.md) lists exactly what it reads and stores.

Reports contain your camera names and addresses, because that is what they are about.
Treat them like your Blue Iris settings before sharing them.

## 🗺️ Roadmap

| Version | What | |
|---|---|---|
| **0.1** | Scan and findings | ✅ released |
| **0.2** | Background monitor, crash pages, daily reports, findings over time | ✅ released |
| **0.3** | Dashboard in your browser: graphs of camera, network and memory over time | ✅ released |
| **0.4** | The bi-doctor app: one shortcut, live dashboard, scan, setup and notes in one place | ✅ released |
| **0.4.1** | Reliability: steady-clock timing, no lost minutes before a crash, faster pages | ✅ released |
| **0.5** | Fewer, clearer findings and new checks from an outside review; the monitor watching itself | ✅ released |
| **0.6** | Deeper analysis: trends over days and weeks, before and after a change, what comes before crashes; a health tile per camera | ✅ released |
| **0.7** | A share-safe export and support bundle | 🗓 planned |
| **0.8** | Optional alerts, email and a daily summary | 🗓 planned |

Details and later ideas are in the [roadmap](ROADMAP.md).

## 🤝 Contributing

Bug reports, wrong findings and Blue Iris 5 test results are all welcome: please use
the [issue templates](https://github.com/ryanmonro3/bi-doctor/issues/new/choose). For
security issues, see [SECURITY.md](SECURITY.md).

```powershell
.\scripts\dev-setup.ps1     # private Python + venv + hash-pinned dev dependencies
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\ruff check .
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the rules that keep users' data out of
the repository, and the [0.2 monitor design](docs/design/0.2-monitor.md) for how the
monitor works and the [0.6 analysis design](docs/design/0.6-analyzer.md) for the
trends and comparisons.

## ⚖️ Not affiliated with Blue Iris

bi-doctor is an independent open-source project. It is not affiliated with, endorsed
by or supported by Perspective Software LLC. "Blue Iris" is a trademark of its owner.

## 📄 License

[MIT](LICENSE). The ZIP code list (`src/bidoctor/core/zipcodes.txt.gz`) is built from the US
Census Bureau's ZCTA gazetteer, a public-domain US government work, with
`tools/build_zip_data.py`.
