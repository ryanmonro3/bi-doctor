# Roadmap

## v0.1 — Scan and findings
- Installer with a private, signature-checked Python; upgrade and uninstall
- Start menu shortcuts: Run scan, Open latest report, Run setup, Set Blue Iris user,
  Monitor status, Add note
- Blue Iris discovery (version 6; version 5 tested with synthetic data only), log
  reading in any regional date format
- Crash, event and system history
- Rules engine and first rule set; `bidoctor scan` and `bidoctor setup`
- Optional Blue Iris API login for live stream health

## v0.2 — Monitor, analysis and reports
- Continuous collector (standard library only, low priority, runs as SYSTEM)
- Pings, port checks, Blue Iris API, log and event watching, crash capture
- Settings snapshots and change log; manual notes
- Analysis: crash correlation, daylight effects, stream-load test
- HTML reports with a page per crash; share-safe export; optional sync to a second PC

## v0.3 — Local web UI
- Browser-based UI on 127.0.0.1 only, with login and HTTPS
- Setup, scan button and findings, monitor status, notes, report browser, export

## v0.4 — LAN dashboard
- The same UI opened to the local network as a read-only dashboard with live status
- Remote access only through a VPN (Tailscale, WireGuard); never port forwarding

## Later
- Prometheus metrics export (alongside blueiris_exporter and Grafana)
- Home Assistant / MQTT integration
- Fully interactive dashboard with date pickers and live queries
- Optional weather lookups to separate cloud cover from daylight effects
- Support bundle for Blue Iris support (crash signature, dump location, timeline)
- Update notifications for new bi-doctor releases
