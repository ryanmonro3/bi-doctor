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
