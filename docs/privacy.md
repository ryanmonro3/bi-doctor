# Privacy

bi-doctor runs only on your PC. It has no telemetry, no update check and no cloud
service. Nothing it reads or writes is sent anywhere.

## What it reads

* **Blue Iris settings** from the Windows registry: cameras, streams, storage
  folders, web server settings, location. Camera passwords and other secrets are
  dropped as they are read and never stored.
* **Blue Iris log files**, for stream losses, reconnects and restarts.
* **Windows event logs**, for Blue Iris crashes, unexpected shutdowns and memory
  warnings.
* **Windows settings**: power plan, page file, disks, firewall rules for Blue Iris,
  listening ports, network adapters, the kind of network the PC is on (Public,
  Private or Domain; not its name), Defender exclusions, time zone, the Blue Iris
  service's start and recovery settings, and what is left of a Blue Iris 5 install
  (folders, services, firewall rules, tasks).
* **The recording folders' file list**: the names, sizes and times of the recording
  files in Blue Iris's storage folders, to find gaps where recordings are cut and files
  Blue Iris no longer counts. No recording is opened. The monitor lists them every 6
  hours.
* **The network**: it pings each camera, the router and one internet address
  (`1.1.1.1` by default; change `internet_target` in `config.json`), and checks
  that each camera's stream port accepts a connection.
* **The Blue Iris web API**, only if you save a Blue Iris user. It sends read-only
  commands (`login`, `status`, `camlist`, `logout`) to Blue Iris on this PC.
* **With the monitor installed**, the same sources continuously (and the file list every
  6 hours): pings every second,
  the web API every 15 seconds (one session), new Blue Iris log lines every 10 seconds,
  new Windows events every minute, and Windows' performance counters for the Blue Iris
  process (CPU, memory, handles, GPU use), and how long Windows has been running. Web logins are counted per minute by where
  they came from (this PC, the local network, outside); the address and user name are
  not kept. The same goes for addresses Blue Iris banned.
* **Camera stream paths** are kept without credentials: user names, passwords and
  tokens in them are replaced with `<redacted>` before anything is stored or shown.

What it works out from this, such as the trends, what changed after an update and what
came before a crash, is calculated on this PC from the store when you open the
dashboard, a report or `bidoctor compare`, or when the checks run. Nothing about it is
sent anywhere.
## What it stores

Everything lives in `%ProgramData%\bi-doctor`, readable only by SYSTEM and
Administrators:

| Folder | Contents |
|---|---|
| `config` | Your answers to `bidoctor setup` (camera tags, location) |
| `reports` | Scan reports (`findings.html`, `findings.json`); with the monitor, crash pages (`crashes\`) and daily reports (`daily\`) |
| `data` | API login state (failure count and time only); with the monitor installed, its database (`monitor.db`: measurements, events, settings snapshots, findings and your notes), status file and log |
| `secret` | The Blue Iris user's password, encrypted with Windows DPAPI |

## The app

The bi-doctor app (Start menu > bi-doctor, from 0.4) is a small web server that runs only
while you use it:

* It listens on `127.0.0.1` only, on a port Windows picks, and stops 20 minutes after
  you last used it (a tab left open does not keep it running; a scan it started
  finishes first). Nothing on the network can reach it.
* It opens with a one-time link (usable once, within 2 minutes). The tab then gets a
  session token, kept in that tab only and sent with each request; never a cookie,
  because cookies for `127.0.0.1` are shared with every other program listening there.
* Every request is checked: the `Host` must be `127.0.0.1:<port>`, requests from
  other web pages are refused, and nothing is answered without the session.
* It runs as administrator (the data is administrators-only); your browser does not.
* It reads what the commands read, and writes only what they write: bi-doctor's
  settings (Setup), notes, and scan reports. The Blue Iris password, the monitor's
  installation and turning checks off stay out of it.
* While it runs it keeps `data\app.json` (its port and a secret for opening a second
  window); the one-time link is passed to the browser through
  `%LOCALAPPDATA%\bi-doctor\view\open-bi-doctor.html`, deleted when the link is used.
  A program already running as you could read that file first and use the link;
  bi-doctor does not protect against programs already running as you (they could read
  your browser too). Reports open in the app in a frame that runs no scripts.

Reports contain your camera names, addresses and Blue Iris details, because that is
what they are about. Treat them like your Blue Iris settings: do not post them
publicly as they are.

## Reporting a wrong finding
Each finding in a report and in the app has a **Was this finding wrong?** link. It opens
bi-doctor's issue form on GitHub in your browser, but only when you click it. The link
carries nothing but the check's ID (for example NET-001) in the title; the camera
names, addresses and evidence in the finding are not in it, and you decide what to
write in the form (the form asks you not to paste names or addresses).
## Removing it

`Uninstall bi-doctor` removes the program and keeps your data. To remove the data
too, run this in an administrator PowerShell window:

```
& "C:\Program Files\bi-doctor\installer\uninstall.ps1" -RemoveData
```

Or, after uninstalling, delete `C:\ProgramData\bi-doctor`.

## Sharing a report

A share-safe export that removes addresses, names and other details is planned. Until
then, if you post a finding for help, copy the text of the finding and replace
camera names, IP addresses and hostnames by hand.
