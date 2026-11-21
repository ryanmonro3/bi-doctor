# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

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
