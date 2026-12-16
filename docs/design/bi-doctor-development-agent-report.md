# bi-doctor: Blue Iris integration and 0.2 release brief

> Historical: a brief written before 0.2, kept for reference. Its first ticket, telling healthy,
> unhealthy and unobserved apart, is built (`rules/coverage.py`); the designs for what
> shipped are in this folder.

Prepared for the coding agent · 2026-11-26  
Scope: `ryanmonro3/bi-doctor`, `main` as inspected. This is a targeted source review, not a complete audit. No tests were run and no live Blue Iris host was accessed for this report. Confirm the current branch and existing tests before implementing any ticket.

## Start here

Implement **PR 1: API trust and coverage** first. Preserve the current read-only, local-only Blue Iris integration, and make the difference between healthy, unhealthy, and unobserved explicit in both rules and reports. Do not expand the command surface or add a dependency for this PR. Add regression tests before changing behavior. Run the relevant tests, then the full suite and lint; report what ran and what still needs a Windows host.

**Product boundary:** bi-doctor may write its own data, reports, and explicitly approved monitor installation, but must not change Blue Iris, Windows configuration as part of diagnostics, or cameras. Do not log into cameras, access the live clip database, require a Blue Iris administrator account, or send diagnostic data off-host. Use fake HTTP responses and sanitized fixtures for automated tests; never commit real credentials, challenge responses, session IDs, camera addresses, raw logs, or dumps.

## Evidence and compatibility

| Evidence | What it supports | What it does not establish |
|---|---|---|
| `README.md`, `ROADMAP.md`, `docs/design/0.2-monitor.md` | 0.1 scan released per repo; 0.2 monitor built and in live testing per repo; local SQLite store, SYSTEM scheduled task, separate collectors, daily and crash reports | The current soak outcome or broad platform coverage |
| `docs/design/research-0.2.md` | Date/log formats and correlations observed on one 8-camera Blue Iris 6.0.9.17 host | A stable vendor schema, portable thresholds, or a causal explanation |
| Repo README | Tests reported for 6.0.9 and 6.1.6; BI5 represented by synthetic data | Any particular four-component 6.1.6 build unless recorded separately; live BI5 support |
| Blue Iris [6.x changelog](https://blueirissoftware.com/changelog6.pdf) and [Updates](https://blueirissoftware.com/?page_id=344) | Version-specific changes; the Updates page reviewed listed 6.1.6.1 dated November 17, 2026 | That this was the build installed on the test machine |
| [UI3 source](https://github.com/bp2008/ui3) | Practical compatibility evidence for commands and field handling | A guarantee that fields, types, permissions, or units are stable |

## Blue Iris integration decisions

- **Web API:** Keep the optional dedicated non-admin user and local `POST /json` calls. `login` and `logout` manage the session; `camlist` and `status` supply diagnostics. Reuse the monitor session. Camera-group permissions limit what a user sees. Infer restricted visibility only from affirmative evidence or show visibility as unknown; do not assume an empty response is permission-related. The legacy challenge protocol is not a reason to expose this integration remotely. Keep the two-refusal, 15-minute login guard. The Blue Iris 6.1.6.0 admin `config` command can write settings; do not add it to this app. See `docs/blue-iris-user.md` and the vendor changelog.
- **Logs and settings:** Keep Blue Iris logs as first-party evidence of what the application reported, but track whether logging is enabled, readable, and current. Treat registry values as version-sensitive. For profile-specific settings, distinguish confirmed active profile, inherited/top-level value, and assumed profile. Track timestamps, source, and build. Do not assume or persist undocumented values indiscriminately.
- **Windows:** Application Error 1000 and WER 1001 are evidence about a crash; service termination events and Blue Iris restart markers can corroborate without implying additional crashes. Kernel-Power 41 indicates an unclean shutdown, not a root cause. Follow the service PID rather than counting the console as the recorder. Report committed memory separately from physical RAM and do not infer AI execution from GPU activity alone. Sources: [Microsoft application crash guidance](https://learn.microsoft.com/en-us/troubleshoot/windows-server/performance/troubleshoot-application-service-crashing-behavior), [Kernel-Power 41](https://learn.microsoft.com/en-us/troubleshoot/windows-client/performance/event-id-41-restart), and [GPU engine capabilities](https://learn.microsoft.com/en-us/windows-hardware/drivers/display/enumerating-gpu-nodes).
- **Network:** Ping and TCP port reachability are supporting signals, not proof of healthy video. Compare cameras and shared network targets; distinguish a single-device fault from a possible shared-path issue. A failed ping with healthy video is not a camera outage.
- **Version-specific interpretation:** The vendor changelog records a keyframe-based watchdog change in 6.1.4.4. On applicable builds a stream can still send frames when Blue Iris flags no signal; check keyframe cadence and smart codec only when evidence fits. Reconnect-related crash, GPU reset, database deadlock, and AI timing changes in the changelog are candidate explanations or compatibility notes, not diagnoses. Record the running build with incidents and split comparisons at upgrades.

## Implementation backlog

Paths in this section are relative to `src/bidoctor/` unless otherwise noted.

### PR 1 · P0 · Enforce the API boundary and propagate valid coverage

**Files:** `api/client.py`, `api/snapshot.py`, `monitor/collectors/api.py`, `monitor/collectors/findings.py`. Start with `tests/test_api.py`, `tests/test_monitor_api.py`, and `tests/test_monitor_findings.py`.

**Observed in source:** `BlueIrisApi.call()` accepts arbitrary commands and keyword parameters; loopback is checked on the initial URL. The command runner marks wrong-shaped responses as successful in some paths. The monitor polls `camlist` and `status` before processing either, so a failing second command can discard successful first-command data. `FindingsCollector` already ignores API snapshots older than 120 seconds, but this will not catch fresh, invalid data that was labeled successful.

**Implement:**

1. Own command construction at the API boundary. Only `camlist` and `status` through the diagnostics command method, with explicitly supported parameters (none required by current callers); keep login/logout on their dedicated paths. Validate loopback endpoint configuration, disable redirects and proxies, and keep errors free of session and credential material. Preserve the current cooldown across scan and monitor; test concurrent attempts and serialize guard updates/attempts if required to enforce it.
2. Validate command response envelopes and payloads independently. Preserve good camera data if status fails, and vice versa. Restrict parsing to finite values and supported flag representations; missing, null, invalid, and zero must not collapse into one state. Treat a valid empty list as a successful empty list, not proof of zero configured cameras. Record command-level status and freshness explicitly. Keep `api` optional.
3. Propagate availability into findings. A rule whose input was absent, invalid, or stale cannot confirm recovery; preserve the finding and expose why its status could not be evaluated. Let unrelated rules continue evaluating. Inspect the finding update/store path before making lifecycle changes.
4. Extend versioned JSON additively if possible. `docs/formats.md` requires a version bump for a removed/renamed field or changed meaning; preserve old semantics or version and document the change.

**Acceptance:** fake transport proves unknown commands, unexpected parameters and redirects produce no disallowed request. Verify valid/empty/malformed `camlist`, partial success in both directions, unsupported flags, missing/null/zero values, non-finite numerics, expired session recovery, and concurrent login failures. From both scan and monitor outputs, distinguish healthy, confirmed no-signal, and unobservable for the same camera. A telemetry gap cannot clear a live finding.

### PR 2 · P0 · Preserve crash evidence and timing precision

**Files:** `monitor/incidents.py`, `monitor/collectors/api.py`, relevant report renderers and `tests/test_monitor_crash.py`.

**Observed:** the incident summary treats several distinct observations as stream losses, including a no-signal counter increase timestamped when polled and some connection failures. One episode can appear in both log and API evidence. The fallback text can imply memory was fine when no samples exist. The event slice also caps the timeline before summary generation; check that busy windows do not hide events closest to the crash.

**Implement:** preserve raw observations with source, observation time and temporal precision. Render log-recorded loss, reconnect, failed connection, and API counter increase separately. Associate corroborating observations in the summary only where defensible. When successive usable polls bound a counter change, represent that window instead of assigning an exact event time; if it straddles the crash, do not claim the event preceded it. Retain counter delta without inventing individual timestamps. Render memory coverage separately from memory pressure. Compute the near-crash summary from the relevant evidence even when display rows are capped.

**Acceptance:** one log loss plus one corresponding counter increase preserves two observations without claiming two losses; gaps, multi-increment jumps, counter resets, multiple nearby independent losses, high-volume windows, and missing memory get defensible output. Compare the JSON and HTML. In the field dataset, 116 of 316 crashes followed a logged loss within 60 seconds, versus 6.5% of observed time in those windows. This is a lead, not a cause. Later analysis should merge overlapping windows and account for shared time-of-day patterns, build changes, and missing coverage.

### PR 3 · P0 · Harden incremental Blue Iris log collection

**Files:** `monitor/collectors/bilog.py`, `discovery/bilog.py`, `tests/test_monitor_bilog.py`, `tests/test_bilog_encodings.py`, `tests/test_dst.py`.

**Observed:** `path.read_bytes()[:65536]` reads the whole file before slicing. On rollover the tailer reads the older file at most once before moving on; it can leave unread data when the backlog exceeds the 5 MiB read limit. Same-name replacement detection currently depends on a size decrease below the cursor.

**Implement:** read a bounded header from an open file; keep bounded batches and drain the old file before advancing; distinguish file identity from name where available. Preserve incomplete lines until they can be finished or report a gap if the file is gone. Check whether persisted cursors can advance before records are durable; if so, design replay/deduplication or checkpointing accordingly. Include Windows-local timestamp and daylight-saving cases without claiming ambiguous source timestamps are exact.

**Acceptance:** multi-batch rollover, larger same-name replacement, partial line, process restart, UTF-8/UTF-16 and non-UTF-8 fixtures, and repeated local DST hour. Memory remains bounded by the configured read window, not file size. Reconcile input and output counts for the replay tests.

### PR 4 · P1 · Distinguish camera transition from loss of observation

**Files:** `monitor/collectors/api.py`, `api/snapshot.py`, rules consuming the API snapshot, `tests/test_monitor_api.py`.

**Observed:** elapsed time can satisfy the 60-second downtime debounce across a polling gap. Pausing or disabling a down camera can clear it and emit `camera_up` even without healthy video evidence.

**Implement:** distinguish healthy, no-signal pending confirmation, confirmed down, paused, disabled, and unobservable. Require fresh evidence for down/up transitions; use monotonic time for elapsed time where appropriate. Rebaseline counters on a detected Blue Iris restart, and handle missing cameras without guessing whether they were removed or hidden. Preserve exact running build and API observation time where available.

**Acceptance:** a camera initially down, a gap longer than the debounce, a down camera being paused, a real recovery, removed/hidden camera, and a restart with counters reset or already advanced.

## 0.2 release checklist

| Scenario | Evidence to save |
|---|---|
| Live Blue Iris 6.0.9.17 and exact available 6.1.6.x build | `bidoctor api-probe` results reconciled to the console. Record full build, Windows release, service/desktop mode, account scope, enabled logging, confirmed active profile and field presence/units. Compare all-camera with restricted-group non-admin users. Save sanitized fixtures only. |
| Watchdog on a spare camera or test host | Compare pre-6.1.4.4 and later if available; distinguish short reconnect, open port without usable video, and keyframe starvation. Do not disrupt the production recorder to run this test. |
| Windows lifecycle | Confirm service PID selection with console open/closed, normal restart and reboot, missing logs and unavailable API, and monitor recovery under SYSTEM. Use event fixtures for application crashes if no natural incident occurs. |
| One-week live soak | Reconcile natural crashes and sample dropouts/healthy periods manually. Count misclassified and unobservable cases. Verify the project's default budgets: <1% average host CPU, <100 MB RAM, <20 MB/day writes and <1 GB disk at default retention. Measure writes separately from DB growth. Record the existing tradeoff: up to five minutes of buffered per-minute samples can be lost after an unclean stop. If the run is too short to measure steady-state footprint, mark it as projected, not verified. |
| Real BI5 host | Test discovery, file logs, camera-group visibility, limited-user API, and missing fields. Keep support labeled synthetic-only until a live result is recorded. |

Run the repo's documented Windows dev setup if needed, then `.\.venv\Scripts\python -m pytest` and `.\.venv\Scripts\ruff check .`. No passing results are assumed in this report. Record the commit, targeted/full test results, remaining live validation, and any intentional schema changes in the PR description.

## After 0.2

- **0.3 dashboard:** Read versioned reports or a narrow read-only query service. Make coverage gaps and stale data visible. Keep credentials and raw settings outside the dashboard process; loopback binding is not a substitute for local authorization.
- **Recording-gap verification:** Best candidate for the next integration. Prototype bounded, permission-tested `cliplist` metadata queries against verified builds and continuously recorded intervals only. Distinguish no indexed clip, recording not expected, verification unavailable, and clip indexed but frame continuity unverified. Defer direct access to Blue Iris clip storage/database and media playback; use UI3 for viewing. Consult [vendor help](https://blueirissoftware.com/blueiris.pdf) and the installed build's help before deciding on query parameters or time semantics.
- **Support bundles:** Prioritize a redacted incident export. Read existing dump availability without enabling or packaging dumps automatically; see [Microsoft WER LocalDumps guidance](https://learn.microsoft.com/en-us/windows/win32/wer/collecting-user-mode-dumps). Keep MQTT and Syslog optional until a specific missing signal justifies them.
