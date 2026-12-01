# 📚 bi-doctor documentation

## Using bi-doctor

| Page | What it covers |
|---|---|
| [README](../README.md) | What bi-doctor does, how to install and use it |
| [Checks](rules/README.md) | Every check, by area, with what it looks at and how to fix what it finds |
| [Settings](settings.md) | Muting findings, turning checks off, thresholds, monitor settings |
| [A Blue Iris user for bi-doctor](blue-iris-user.md) | Setting up the limited Blue Iris user for live camera checks |
| [Privacy](privacy.md) | What bi-doctor reads, what it stores and where, and how to remove it |
| [Security policy](../SECURITY.md) | How to report a vulnerability, and the design principles behind it |

## For tools and scripts

| Page | What it covers |
|---|---|
| [Stable formats](formats.md) | `findings.json`, `crash.json`, `daily.json`, `config.json`, the data folder and which commands stay stable |

## How it is built

| Page | What it covers |
|---|---|
| [0.2 monitor design](design/0.2-monitor.md) | How the monitor runs, stores data and turns it into findings, crash pages and daily reports; what changed while building it |
| [0.3 dashboard design](design/0.3-dashboard.md) | The dashboard: a page made on request from the monitor's data, what it shows, and why there is no web server yet |
| [Time-of-day check](design/time-of-day-check.md) | NET-007, which replaced NET-002: stream losses that cluster at certain times of day, and what the shape of the pattern says |
| [Research for 0.2](design/research-0.2.md) | Blue Iris 6 log formats, registry values and behaviour the monitor relies on |
| [Blue Iris API fields](design/blue-iris-api-fields.md) | The Blue Iris web API answers bi-doctor reads, and what each field means |
| [Best-practice checklist](best-practice.md) | Configuration checks planned for the 0.4 analyzer, with their evidence |
| [Contributing](../CONTRIBUTING.md) | Development setup, tests, and the rules that keep users' data out of the repository |
| [Roadmap](../ROADMAP.md) · [Changelog](../CHANGELOG.md) | Where the project is going, and what changed in each version |
