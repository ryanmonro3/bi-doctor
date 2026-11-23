# bi-doctor

[![CI](https://github.com/ryanmonro3/bi-doctor/actions/workflows/ci.yml/badge.svg)](https://github.com/ryanmonro3/bi-doctor/actions/workflows/ci.yml)

Diagnostics and monitoring for [Blue Iris](https://blueirissoftware.com/) video
surveillance PCs.

bi-doctor helps you work out whether recording gaps, camera dropouts or crashes come
from Blue Iris itself, from the Windows PC it runs on, or from the network and the
cameras. It has two parts:

* **A scan** reads your Blue Iris settings and logs, Windows' crash history and
  settings, tests the network to every camera, and gives you a list of findings.
  Each finding comes with the evidence and what to do about it.
* **A monitor** runs in the background and records camera, network and Blue Iris
  health around the clock, so that when something goes wrong, the minutes before it
  are on record. It runs the same checks every 15 minutes and tracks when each
  problem started and whether it has gone away.

It only reads. It never changes Blue Iris, Windows or camera settings, and never logs
in to your cameras.

> **Status:** 0.1 (the scan) is released. The monitor is in development for 0.2:
> recording, findings over time, crash pages, notes and the daily report work now. A
> week of testing on a real Blue Iris PC comes before the release.
> See the [roadmap](ROADMAP.md).

## Install

1. Download the latest `bi-doctor-<version>.zip` from
   [Releases](https://github.com/ryanmonro3/bi-doctor/releases) and check it against
   `SHA256SUMS` if you like:
   `Get-FileHash .\bi-doctor-<version>.zip -Algorithm SHA256`
2. Right-click the zip > Properties > tick **Unblock** if shown > OK, then extract it.
3. Double-click **install.cmd** and allow the administrator prompt.

The installer downloads a private copy of Python from python.org's official package,
checks its signature, and installs everything in `C:\Program Files\bi-doctor`. It
does not change your system Python or install anything else. Running it again
upgrades bi-doctor and keeps your settings, data and reports.

## Use

Everything is in **Start > All apps > bi-doctor**. Each shortcut asks for
administrator rights, because bi-doctor's data is readable only by administrators.

| Shortcut | What it does |
|---|---|
| **Run setup** | Tag each camera as wired or Wi-Fi and set your location (used to tell day from night). Do this first. Setup ends by offering to install the monitor. |
| **Run scan** | Checks Blue Iris, Windows and the cameras. Takes about 1½ minutes, mostly a 60-second network test. |
| **Open latest report** | Opens the last scan's report in your browser. |
| **Set Blue Iris user** | Optional. Saves a limited Blue Iris user so bi-doctor can also check live camera status. See [A Blue Iris user for bi-doctor](docs/blue-iris-user.md). |
| **Monitor status** | Shows whether the monitor is running, what it has recorded, and the open findings with when each was first and last seen. |
| **Add note** | Puts a timestamped note on the monitor's timeline, for example after moving an access point, so you can match a change to what happened next. |
| **Uninstall bi-doctor** | Removes the program and the monitor. Your settings, data and reports stay unless you choose to remove them. |


A good routine: run a scan, fix the highest finding you can, wait a day or two,
scan again. Findings from the logs cover the last 30 days, so they improve
gradually; the network test and live checks show a change immediately. With the
monitor installed, **Monitor status** shows the same findings, kept up to date.

## The monitor

The monitor is optional and needs your consent to install. It runs as a Windows
scheduled task:

* as SYSTEM, so it works with nobody logged in, at below-normal priority
* starts with Windows, and is restarted within 5 minutes if it stops
* uses about 50 MB of memory (measured on an 8-camera system)

What it records:

| Source | How often | What |
|---|---|---|
| Ping and port checks | every second (adjustable) / every minute | Loss and latency to each camera, the router and the internet; whether each camera's stream port answers |
| Blue Iris web API | every 15 seconds | Frame rate and bitrate per camera, cameras going offline, Blue Iris CPU and memory, disk and folder use |
| Blue Iris log | every 10 seconds, new lines only | Stream losses, reconnects, restarts, AI check times, decoder and database errors, failed web logins (counted, without addresses or user names) |
| Windows | every minute | Blue Iris crashes, hardware errors, graphics driver resets, disk errors, unexpected shutdowns |
| Blue Iris process and memory | every 15 seconds | Blue Iris CPU, memory, handles and GPU use; the PC's RAM in use and committed memory against the commit limit (RAM plus page file) |
| Settings | every 15 minutes (Windows: hourly) | Blue Iris and Windows settings, stored only when they change, with the differences |

Data is kept for 30 days at one-minute detail (`retention_days`, 7–365) and for a
year as hourly summaries: about 5 MB a day, 150 MB in total, in
`C:\ProgramData\bi-doctor\data`.

After each Blue Iris crash the monitor writes a crash page in
`C:\ProgramData\bi-doctor\reports\crashes`: a timeline from 30 minutes before to 5
minutes after, and what happened just before (which camera lost its stream, how many
seconds before; the last AI check; Windows hardware or driver events). Every night it
writes a daily report in `reports\daily`: per camera stream losses, frame rate,
bitrate, link quality and AI times; crashes; errors; storage against the folder limits;
settings changes, notes, and findings opened or resolved.

```
bidoctor monitor install      # asks first; --yes skips the question
bidoctor monitor status [--json]
bidoctor monitor uninstall    # stops it and removes the task; keeps the data
bidoctor monitor run [--minutes N]   # in this window, for testing
```

## What it checks

39 checks in eight areas. Each has its own page under [docs/rules](docs/rules):

* **Camera setup:** main and sub streams, watchdog timeout for the active profile,
  duplicate cameras
* **Network:** dropouts per camera, dropouts that cluster in daylight, latency and
  packet loss, unreachable devices, wired versus Wi-Fi
* **Stability:** Blue Iris crashes and whether they repeat at the same place,
  crashes that follow a camera's stream dropping, decoder and recording errors,
  hardware errors and graphics driver resets, unexpected Windows shutdowns, low
  memory, crash dumps
* **Storage:** storage limits versus drive size, recordings on the Windows drive,
  disk health, database write errors
* **Security:** web server exposure and HTTPS, failed web logins, firewall profiles,
  remote administration, out-of-date Blue Iris
* **AI:** slow alert checks and errors from Blue Iris's built-in AI
* **System:** location, sleep, antivirus exclusions, log saving
* **Live status** (with a saved Blue Iris user): cameras without signal, cameras
  losing frames, the Blue Iris account bi-doctor uses

You can mute a finding, turn a check off or change its thresholds. See
[Settings](docs/settings.md).

## Command line

The shortcuts run the `bidoctor` command, which you can also use in an
administrator terminal:

```
bidoctor setup
bidoctor scan [--seconds 30] [--no-network] [--json]
bidoctor open
bidoctor set-credentials
bidoctor api-probe
bidoctor monitor install | status | uninstall | run
bidoctor note [text]
bidoctor report crash [--latest | --time "2026-11-22 17:41"]
bidoctor report daily [--date 2026-11-22 | today]
bidoctor rules [off | on | set | reset]
bidoctor mute <key or ID> [--days N | --until DATE] [--reason TEXT]
bidoctor unmute <key or ID>
bidoctor discover [--system]
bidoctor selftest
```

## Privacy

bi-doctor runs entirely on your PC and sends nothing anywhere. See
[Privacy](docs/privacy.md) for what it reads, what it stores and where.

## Requirements

* Windows 10 or 11
* Blue Iris 6 (tested on 6.0.9.17). Blue Iris 5 should work but has only been tested
  with synthetic data; reports from 5.x users are welcome.
* Internet access during installation (to download Python)

## Not affiliated with Blue Iris

bi-doctor is an independent open-source project. It is not affiliated with, endorsed
by or supported by Perspective Software LLC. "Blue Iris" is a trademark of its owner.

## Development

```powershell
.\scripts\dev-setup.ps1     # private Python + venv + hash-pinned dev dependencies
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\ruff check .
```

See [CONTRIBUTING.md](CONTRIBUTING.md), the [roadmap](ROADMAP.md),
[stable formats](docs/formats.md) and the [0.2 monitor design](docs/design/0.2-monitor.md).

## License

[MIT](LICENSE)
