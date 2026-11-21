# bi-doctor

[![CI](https://github.com/ryanmonro3/bi-doctor/actions/workflows/ci.yml/badge.svg)](https://github.com/ryanmonro3/bi-doctor/actions/workflows/ci.yml)

Diagnostics for [Blue Iris](https://blueirissoftware.com/) video surveillance PCs.

bi-doctor helps you work out whether recording gaps, camera dropouts or crashes come
from Blue Iris itself, from the Windows PC it runs on, or from the network and the
cameras. It reads your Blue Iris settings and logs, Windows' crash history and
settings, tests the network to every camera, and gives you a list of findings. Each
finding comes with the evidence and what to do about it.

It only reads. It never changes Blue Iris or Windows settings.

> **Status:** 0.1 (scan) is in testing. Continuous monitoring arrives in 0.2.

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
upgrades bi-doctor and keeps your settings and reports.

## Use

Everything is in **Start > All apps > bi-doctor**. Each shortcut asks for
administrator rights, because bi-doctor's data is readable only by administrators.

| Shortcut | What it does |
|---|---|
| **Run setup** | Tag each camera as wired or Wi-Fi and set your location (used to tell day from night). Do this first. |
| **Run scan** | Checks Blue Iris, Windows and the cameras. Takes about 1½ minutes, mostly a 60-second network test. |
| **Open latest report** | Opens the last scan's report in your browser. |
| **Set Blue Iris user** | Optional. Saves a limited Blue Iris user so scans can also check live camera status. See [A Blue Iris user for bi-doctor](docs/blue-iris-user.md). |
| **Uninstall bi-doctor** | Removes the program. Your settings and reports stay unless you choose to remove them. |

**Monitor status** and **Add note** are placeholders for 0.2.

A good routine: run a scan, fix the highest finding you can, wait a day or two,
scan again. Findings from the logs cover the last 30 days, so they improve
gradually; the network test and live checks show a change immediately.

## What it checks

32 checks in six areas. Each has its own page under [docs/rules](docs/rules):

* **Camera setup:** main and sub streams, watchdog, duplicate cameras
* **Network:** dropouts per camera, dropouts that cluster in daylight, latency and
  packet loss, wired versus Wi-Fi
* **Stability:** Blue Iris crashes and whether they repeat at the same place,
  unexpected Windows shutdowns, low memory, crash dumps
* **Storage:** storage limits versus drive size, recordings on the Windows drive,
  disk health
* **Security:** web server exposure and HTTPS, firewall profiles, remote
  administration, out-of-date Blue Iris
* **System and live status:** location, sleep, antivirus exclusions, log saving,
  and (with a saved Blue Iris user) cameras without signal or short of frames

## Command line

The shortcuts run the `bidoctor` command, which you can also use in an
administrator terminal:

```
bidoctor setup
bidoctor scan [--seconds 30] [--no-network] [--json]
bidoctor open
bidoctor set-credentials
bidoctor api-probe
bidoctor rules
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

See [CONTRIBUTING.md](CONTRIBUTING.md), the [roadmap](ROADMAP.md) and
[stable formats](docs/formats.md).

## License

[MIT](LICENSE)
