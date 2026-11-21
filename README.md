# bi-doctor

[![CI](https://github.com/ryanmonro3/bi-doctor/actions/workflows/ci.yml/badge.svg)](https://github.com/ryanmonro3/bi-doctor/actions/workflows/ci.yml)

Diagnostics and monitoring for [Blue Iris](https://blueirissoftware.com/) installations.

bi-doctor helps you work out whether recording gaps, camera dropouts or crashes come
from Blue Iris itself, from the Windows PC it runs on, or from the network and cameras.

- **Scan** (v0.1, in development): reads your Blue Iris settings, logs and Windows
  crash history, runs a short network test against each camera, and produces a list
  of findings, each with evidence and a suggested fix.
- **Monitor** (v0.2, planned): optional continuous collection of camera latency,
  Blue Iris stream health, crashes and settings changes, with daily reports and a
  detail page for every crash.

> **Status:** early development. Not ready for use yet.

## Not affiliated with Blue Iris

bi-doctor is an independent open-source project. It is not affiliated with, endorsed
by or supported by Perspective Software LLC. "Blue Iris" is a trademark of its owner.

## Privacy

bi-doctor runs entirely on your own PC. It does not send data anywhere. Reports and
data stay on the machine, readable only by administrators. A share-safe export
(planned) removes IP addresses, hostnames, emails, usernames and MAC addresses before
you post anything publicly.

## Live camera checks (optional)

With a limited Blue Iris user saved (`bidoctor set-credentials`, or the Start menu
shortcut "Set Blue Iris user"), scans also ask Blue Iris which cameras have no
signal and which are short of frames. See
[A Blue Iris user for bi-doctor](docs/blue-iris-user.md).

## Requirements

- Windows 10 or 11 (Blue Iris is Windows only)
- Blue Iris 6 (tested on 6.0.9.17). Blue Iris 5 should work but has only been
  tested with synthetic data; reports from 5.x users are welcome.

## Development

```powershell
.\scripts\dev-setup.ps1     # private Python + venv + hash-pinned dev dependencies
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\ruff check .
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Plans are in [ROADMAP.md](ROADMAP.md).

## License

[MIT](LICENSE)
