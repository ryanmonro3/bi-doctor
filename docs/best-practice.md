# Best-practice checklist (configuration checks planned for 0.5 and later)

These are the configuration checks planned for bi-doctor's best-practice analyzer.
Each one is read-only: bi-doctor recommends, and you decide whether to change
anything. Nothing here needs a camera login.

**Source** says where the recommendation comes from:

* **Guide:** the Blue Iris 6 user guide (Perspective Software).
* **Measured:** what a real system shows ([research-0.2.md](design/research-0.2.md)).

**Status**:

* **Built:** already a check in bi-doctor.
* **Verified:** the data is available to bi-doctor and its meaning is confirmed.
* **Needs evidence:** the setting or its effect is not confirmed yet. It will not
  become a check until it is.
* **Not possible:** the data is not available read-only to a limited Blue Iris
  user, or reading it would break a project rule.

## Cameras and streams

| Check | Recommendation | Data | Source | Status |
|---|---|---|---|---|
| Sub stream | Cameras over 2 MP have a sub stream configured | Registry `ip_subpath`, resolution | Guide | Built (CAM-002) |
| Main and sub stream differ | The sub stream is not the main stream again | Registry | Guide | Built (CAM-001) |
| Frame rate | The camera sends at its usual rate | API `FPS` against the monitor's per-minute history; without the monitor, Blue Iris's max frame rate (registry `interval`) | Guide, measured | Built (API-002) |
| Direct-to-disc | Recordings are not re-encoded | Registry `Clips\<profile>\transcode` = 0 for the active profile | Guide, measured (confirmed on one camera by the user) | Verified |
| Overlays | Blue Iris text and graphics overlays are off when recording Direct-to-disc | Registry `overlays` = 1 means on (confirmed by the user) | Guide | Needs evidence: whether overlays cost CPU with Direct-to-disc |
| Hardware decoding | Consistent across cameras; no decoder failures | Registry `ip_hwaccel` per camera, `Options\hwaccel`; log `HW decode could not start` | Guide, measured | Verified |
| Watchdog | A timeout of about 30 s on cameras that drop | Registry `Watchdog` and per-profile `Watchdog\<n>` | Measured | Built (CAM-003) |
| Key-frame rate | 0.25–1.00 (warning below 0.20 with Direct-to-disc, below 0.40 with limit decoding) | Not in the API for a limited user; registry `keyrate` is a re-encode setting | Guide | Not possible |
| Codec profile | H.264 main profile, no "smart" or "+" codec modes | Camera settings | Guide | Not possible (needs a camera login) |
| Stream buffer | At least 5 seconds | Registry value not identified | Guide | Needs evidence |

## Blue Iris and Windows

| Check | Recommendation | Data | Source | Status |
|---|---|---|---|---|
| Runs as a service | Blue Iris runs as a Windows service under a named administrator account, not LocalSystem | Registry `Options\Service`, Windows service account | Guide, measured | Verified |
| Antivirus | Exclude the `BlueIris.exe` process, the database folder and the storage folders | Defender settings; Blue Iris's own log line `Missing Windows Security ... process exclusion for BlueIris.exe` | Guide, measured | Built (SYS-003); the log line adds evidence |
| Memory | At least 1 GB of RAM per camera, 8 GB minimum | Windows | Guide | Verified |
| CPU | Average Blue Iris CPU at or below 60–75% | Monitor history | Guide | Needs the 0.2 monitor |
| Version | Blue Iris is up to date | Registry, log `Version ... is now available` | Guide | Built (SEC-004) |
| Blue Iris 5 leftovers | No old Blue Iris services, scheduled tasks or folders after an upgrade | Windows services, tasks, folders | Measured | Verified |
| AI model and GPU | AI checks finish quickly; the model suits the GPU | Registry `AI\primarymodel`, `AI\gpuname`; log AI times | Measured | Built in 0.2 (AI-001) for speed; model advice needs evidence |
| AI keeps the GPU | The AI does not lose the GPU and fall back to the processor | Log `GPU lost during analysis`, `unavailable, using CPU` (seen in November 2026) | Measured | Built (AI-003) |
| External AI server | A separate AI server (such as CodeProject.AI) answers Blue Iris | Log `AI: not responding` from cameras; `CodeProject.AI: is online` (both seen in July 2026). The registry's `deepstack_*` values stay set after a move to the built-in AI, so they do not tell which is in use | Measured | Built (AI-004), from the log only |

## Storage and database

| Check | Recommendation | Data | Source | Status |
|---|---|---|---|---|
| Folder limits fit the drive | Size limits add up to less than the drive | Registry, Windows volumes | Guide | Built (STO-001) |
| Over-allocation | Free space minus (allocated minus used) stays positive | API `status.disks` | Guide, measured (formula confirmed) | Verified |
| Recordings off the Windows drive | Continuous recording is not on the system drive | Registry, Windows | Guide | Built (STO-002) |
| Database placement | The database folder is on fast local storage and not inside a recording folder | Registry `clips\db`, storage paths, disk type | Guide | Verified |
| Retention | Recordings are kept as long as the folder limits intend | API `status.folders` age; log `Delete: over quota` | Measured | Verified |
| Database health | Blue Iris can add clips to its database | Log `AddToBIDB failed`, `live.sem stuck`, `could not obtain exclusive DB access` | Measured | Built in 0.2 (DB-001) |
| Nightly compaction | Compaction (2 am by default) finishes quickly; recording pauses while it runs | Log `DBCompact: started` and `DBCompact: OK` (about 0.6 s a night on the test PC) | Guide, measured | Built (DB-002) |
| Clip cutting | No gap in the recording where Blue Iris cuts it at the size limit | Registry `Clips\groupgb` (tenths of a GB: 40 = 4.0 GB; files stop at 3.91 GiB) and `breaktime` (seconds), also in the profile subkeys `Clips\1`–`7`; the recording files' names (start) and last write times (end) | Forum reports, measured (no gap on the test PC: the next file starts 0.5 s before the last ends) | Built (STO-006) |
| Files Blue Iris counts | Every recording file in a folder is in Blue Iris's database | Folder listing (sizes only) against API `status.folders` `used` (899.7 GB of files, 899.4 GB counted on the test PC) | Measured | Built (DB-003) |
| Schedule and pause | No schedule, profile or pause turns recording off unnoticed | Registry `Options\use_schedule` (0 on the test PC), `Options\schedules`, per-camera `active`, `pausebits`; no profile, schedule or pause lines in five months of logs | Forum reports | Needs evidence (the test PC uses no schedule) |

## Web server and security

| Check | Recommendation | Data | Source | Status |
|---|---|---|---|---|
| Authentication | Required for all connections | Registry `server\authenticate` | Guide | Built (SEC-005) |
| HTTPS | HTTPS on (the guide suggests port 8443) for access from outside | Registry | Guide | Built (SEC-001) |
| Failed logins | No repeated failed logins, especially from outside | Log `AuthFailed` | Measured | Built in 0.2 (SEC-006) |
| Certificate | The HTTPS certificate is not about to expire | Local TLS handshake to the HTTPS port | Guide | Needs evidence (HTTPS is off on the test system) |
| Secure session keys | On | Registry value not identified | Guide | Needs evidence |

## Not planned

* **Changing settings, benchmarking decoders, registry rollback.** bi-doctor is
  read-only.
* **Testing camera streams directly, or reading codec details from a camera.** These
  need camera logins.
* **Reading the Blue Iris clip database.** Opening it while Blue Iris writes to it
  risks the lock problems the database checks look for.
* **Detecting an open console.**
