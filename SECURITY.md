# 🔒 Security policy

## Reporting a vulnerability

Please report security issues privately using GitHub's
[private vulnerability reporting](https://github.com/ryanmonro3/bi-doctor/security/advisories/new)
rather than opening a public issue.

Include the bi-doctor version, the Blue Iris version and steps to reproduce. Do not
include real IP addresses, passwords or camera credentials; use the share-safe export
(`bidoctor export --share`, once available) if you need to attach data.

## Design principles

- bi-doctor runs locally and makes no outbound connections except to your own
  cameras, your router, a configurable internet ping target and, during install,
  python.org/NuGet and PyPI for verified downloads. With a saved Blue Iris user, it
  also talks to Blue Iris's own web server on this PC (`127.0.0.1`), with read-only
  commands and one session.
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
- v0.1 and v0.2 do not run a web server.

## Supported versions

Only the latest release receives fixes.
