# 🔒 Security policy

## Reporting a vulnerability

Please report security issues privately using GitHub's
[private vulnerability reporting](https://github.com/ryanmonro3/bi-doctor/security/advisories/new)
rather than opening a public issue.

Include the bi-doctor version, the Blue Iris version and steps to reproduce. Do not
include real IP addresses, passwords or camera credentials. A share-safe export that
removes names and addresses is planned for 0.7; until then, replace them by hand.

## Design principles

- bi-doctor runs locally and makes no outbound connections except to your own
  cameras, your router, a configurable internet ping target and, during install,
  python.org/NuGet and PyPI for verified downloads. With a saved Blue Iris user, it
  also talks to Blue Iris's own web server on this PC (`127.0.0.1`), with read-only
  commands and one session. Nothing is sent when you click a link in a report: the
  browser opens GitHub only then (the docs links and "Was this finding wrong?", whose
  address carries nothing but the check's ID).
- The monitor runs as SYSTEM from a scheduled task that is created only after the user
  agrees. It never changes Blue Iris, Windows or camera settings. Python runs in isolated
  mode, from the admin-only program folder, with no settings taken from environment
  variables.
- The data folder (and a program folder outside Program Files) must be owned by
  Administrators or SYSTEM and contain no links; the installer refuses anything else.
- Camera stream paths are scrubbed of credentials before anything is stored or shown.
- The Blue Iris API password is stored with Windows DPAPI (machine scope) in a file
  readable only by SYSTEM and Administrators. It is never written to logs.
- Credential-like settings read from Blue Iris are stored only as a short salted hash.
- The installer accepts only the python.org Python package whose SHA-256 is pinned in it,
  and checks the Python Software Foundation signature on python.exe and its DLL.
- Releases are built by GitHub Actions pinned to full commit SHAs, from tags on main. Each
  draft lists the SHA-256 of its files; public releases carry a build provenance
  attestation (`gh attestation verify <zip> -R ryanmonro3/bi-doctor`).
- **The app (0.4 and later) runs a small web server on this PC.** It is started by the
  Start menu shortcut and stops by itself 20 minutes after its page was last used (an
  open tab that is left alone does not keep it running; a scan it started finishes
  first). The scan, the monitor and the dashboard page file do not run a server.
  - It listens on `127.0.0.1` only, on a port Windows picks, so nothing on the network
    can reach it. It runs as administrator, because bi-doctor's data is readable only by
    administrators; your browser does not.
  - Any program or web page on this PC can reach a port on `127.0.0.1`, so every request
    is checked: the `Host` header must be `127.0.0.1:<port>` exactly (a defence against
    DNS rebinding), a request that carries an `Origin` must carry this server's, a POST
    must carry one, and nothing is answered without the session.
  - The browser gets in with a one-time launch key that works once, within 2 minutes. The
    tab then holds a session token that it sends in a header (`X-BiDoctor-Session`). It
    is never a cookie: a cookie for `127.0.0.1` goes to every other program listening
    there. Keys and tokens are compared in constant time.
  - The key reaches the browser through a small file in your own profile
    (`%LOCALAPPDATA%\bi-doctor\view\open-bi-doctor.html`), deleted when the key is used.
    A program already running as you could read it first; bi-doctor does not protect
    against programs already running as you (they could read your browser too).
  - Request bodies are capped at 64 KB. Responses carry `nosniff`, `no-referrer`,
    `no-store`, `X-Frame-Options: DENY` and same-origin resource and opener policies, and
    a Content-Security-Policy that allows only the page's own scripts (by hash, no inline
    scripts) and no framing. Reports are shown in a frame that runs no scripts.
  - The app reads what the commands read and writes only bi-doctor's settings (Setup),
    notes and scan reports. The Blue Iris password, installing or removing the monitor,
    and turning checks off are not in it.
  - Page scripts put document data into the page only as text or SVG attributes, never as
    HTML, and the reports escape everything they show.
  See [privacy](docs/privacy.md#the-app) and the [app design](docs/design/0.4-app.md).

## Supported versions

Only the latest release receives fixes.
