# 🤝 Contributing

Thanks for helping. A few rules keep users' data safe and the tool reliable.

## Setup

```powershell
.\scripts\dev-setup.ps1
```

This unpacks a private, signature-checked Python into `.python\`, creates `.venv\`,
installs hash-pinned dependencies and enables the git hooks in `.githooks\`.

Run tests and lint before opening a pull request. CI also runs a 10-minute monitor soak
test (`python tools/monitor_soak.py 600`), the PowerShell tests (Pester 5), and a clean
install, upgrade and uninstall with the monitor's scheduled task on a fresh Windows
runner.

```powershell
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\ruff check .
.\.venv\Scripts\ruff format --check .
```

## Never commit personal data

The pre-commit hook and CI block commits containing email addresses, non-documentation
IP addresses, MAC addresses, Windows hostnames, tokens and keys.

- Test fixtures must use documentation values: IPs from `192.0.2.0/24`,
  `198.51.100.0/24` or `203.0.113.0/24`, emails at `example.com`, MACs
  `00:00:5E:00:53:xx`, camera names like `cam-1`.
- Sanitise anything copied from a real installation before it enters the repo.
- You can add your own identifiers (your email, hostnames, public IP) to a
  `private-blocklist.txt` file at the repository root, one per line. It is gitignored
  and the hook checks every commit against it.
- Harmless tokens that look like IP addresses (Blue Iris version numbers) go in
  `.pii-allowlist`.
- Use your GitHub noreply address as your commit email.

## Code layout

- `src/bidoctor/core`: library functions shared by the CLI and the future UI (scan,
  config, paths, saved credentials).
- `src/bidoctor/monitor`: the background monitor: runtime, collectors, store, scheduled
  task, crash pages and daily reports. **Standard library only.**
- `src/bidoctor/collector`: ping and port primitives shared by the scan and the monitor.
- `src/bidoctor/discovery` (Blue Iris, logs, Windows), `rules` (checks), `analysis`,
  `report` (HTML), `api` (Blue Iris web API), `cli`.

Every CLI command should be a thin wrapper around a library function. New rules need
a passing and a failing test case and a page in `docs/rules/`; then run
`python tools/rules_index.py` to update the [list of checks](docs/rules/README.md) (a test
fails if it is out of date). The [documentation index](docs/README.md) lists the other
pages.

## Dependencies

Runtime dependencies are pinned with hashes. To change them, edit the `.in` file and
recompile with `pip-tools` using `--generate-hashes`.
