# Research for 0.2: what one Blue Iris 6 system shows

One read-only run on a Blue Iris 6.0.9.17 PC with 8 network cameras, the built-in
AI and four months of logs (July to November 2026). It read the registry, the
Blue Iris log files, the Windows Application and System logs, performance
counters, and the service, task and uninstall lists. Nothing was changed. The raw
output stays private; this page lists only formats, counts and conclusions.

One system is not a sample of all systems. Where a result depends on this PC's
setup, it says so.

## Summary

| Planned item | Buildable? | Evidence |
|---|---|---|
| Crash correlation with stream losses | **Yes, and important** | 37% of crashes within 60 s after a stream loss, against 6.5% by chance |
| Crash correlation with AI checks | Yes, but no link here | 2.5% of crashes within 60 s after an AI check, against 3.3% by chance |
| STB-006 hardware errors and driver resets | Yes | Events are readable; none on this PC in 30 days |
| AI-001 slow AI checks | Yes | Every AI check's time is in the log |
| AI error tracking | Yes | Six error formats found |
| Hardware decoding fallback | Yes, from the log | `HW decode could not start (N)` exists |
| GPU and process counters | Yes | All four GPU counter sets exist; AI runs inside BlueIris.exe |
| Direct-to-disc check | Yes | `transcode` 0 on every recording profile |
| Database health | **New, yes** | Three database error formats, thousands of lines over two months |
| Blue Iris 5 leftovers | Yes, nothing here | One service, no tasks, no Blue Iris 5 folder |
| Failed web logins | Yes | `AuthFailed` line captured from a deliberate wrong password |
| Overlays | Partly | `overlays` 1 means overlays on; their cost with Direct-to-disc is unconfirmed |

## Crashes and what came before them

Crash times are from the Windows Application log (316 Blue Iris crashes inside the
log's time span). For each crash, the research found the most recent stream loss
(`Signal: … loss`) and AI check before it in the Blue Iris log.

"By chance" is the share of all time that lies within that window after an event.
If crashes had nothing to do with the events, about that share of crashes would
fall inside the window.

| Before the crash | Within 10 s | Within 60 s | By chance (60 s) | Within 5 min | By chance (5 min) |
|---|---|---|---|---|---|
| A stream loss (any camera) | 56 (18%) | 116 (37%) | 6.5% | 157 (50%) | 16% |
| An AI check | 1 | 8 (2.5%) | 3.3% | 35 (11%) | 12% |
| An NTFS event in the System log | 0 | 0 | | 1 | |

**Conclusion:** on this system, crashes cluster tightly after stream losses,
about 6 times more often than chance within 60 seconds. AI checks show no link.
This matches the crash signature (84% at the same address) and the daytime peak
of both crashes and stream losses. It suggests Blue Iris crashes while handling a
camera dropout or reconnect.

### Per camera

The same comparison per camera and per kind of signal line. Cameras are
anonymised. "Ratio" is crashes seen divided by crashes expected by chance.

Crashes within 10 seconds after the camera's `Signal: main stream loss`:

| Camera | Losses | Crashes within 10 s | Expected | Ratio | Within 60 s | Expected | Ratio |
|---|---|---|---|---|---|---|---|
| A (Wi-Fi) | 6,835 | 38 | 1.6 | **24** | 60 | 5.2 | 11.5 |
| B | 1,279 | 6 | 0.4 | 15 | 32 | 2.1 | 15 |
| C (Wi-Fi) | 6,750 | 7 | 2.1 | 3.4 | 56 | 10.7 | 5.2 |
| D (Wi-Fi) | 1,804 | 3 | 0.6 | 5.4 | 8 | 3.0 | 2.7 |
| E | 2,622 | 3 | 0.8 | 3.7 | 13 | 4.0 | 3.2 |
| Three wired cameras | 330 | 0 | 0.2 | | 3 | 0.5 | |

* **Camera A stands out.** When a crash follows its stream loss, it is almost
  always **2 to 6 seconds** later (33 of its 38 crashes within 10 s). That fixed
  delay looks like one step of Blue Iris's reconnect handling for that camera.
  It is not the watchdog: camera A's watchdog timeout in the active profile is
  30 seconds (see "Watchdog settings are per profile" below).
* Cameras B and C precede crashes too, with a wider spread of delays (2–60 s).
* `Signal: restored` (the reconnect finishing) shows the same pattern: 70 crashes
  within 10 s against 5.2 expected. For camera D it is 18 against 0.9.
* `Signal: Failed to connect` and socket errors show a weaker link (3 times
  chance), so the crash is more likely on the drop or the reconnect than on a
  failed attempt.

**For the check (STB-007):** report each camera whose stream losses or reconnects
are followed by a crash within 10 seconds at least 5 times chance, with at least 5
such crashes, and show the typical delay. That would name cameras A, B and D here.

## Windows System log (30 days)

| Event | Count |
|---|---|
| WHEA hardware errors | 0 |
| Display driver resets (Display 4101) | 0 |
| Kernel-Power 41, EventLog 6008 (unexpected power loss) | 0 |
| Disk, StorPort, stornvme errors | 0 |
| NTFS 98 (volume is healthy) | 34, all informational |
| Service Control Manager 7031 (Blue Iris service terminated unexpectedly) | 223 |

Hardware and driver faults are unlikely here. STB-006 is still worth building as
a general check, because on other systems a graphics driver reset is a common
cause of Blue Iris freezes. The 7031 events repeat the crash count from the
Application log and add nothing new.

## Blue Iris log formats

Log lines are `level <TAB> time <TAB> object <TAB> message`. The object is a camera
short name, a fixed name such as `App`, `AI`, `DB`, `Server`, `New`, or a web user
name. Formats below have numbers shown as `N`.

### AI

| Format | Object | Level | Meaning |
|---|---|---|---|
| `AI: [Objects] person:N% [N,N N,N] Nms` | camera | 9 | Detection, with time taken. Also `[Faces]`, and custom models like `[ipcam-dark]` |
| `Trigger: Alert canceled [nothing found] Nms` | camera | 9 | AI found nothing, with time taken |
| `Trigger: Alert confirmed [person:N%]` | camera | 9 | Alert kept, no time |
| `AI: error N` | camera | 1 | AI error |
| `AI: not responding` | camera | 1 | AI did not answer |
| `Init <model>.onnx failed: Exception during initialization: …` | AI | 1 | A model failed to load |
| `Init  failed: Load model from  failed: … File doesn't exist` | AI | 1 | Model file missing |
| `Person processing failed: Detection error: onnxruntime.dll!…` | AI | 1 | Detection crashed inside the AI runtime |
| `Analysis failed: …` | AI | 1 | Detection failed (the rest of the line is unreadable bytes) |
| `KnownFaces.Init failed` | AI | 1 | Face recognition failed to start |

The faces and objects lines of one check share a timestamp and time; count a check
once per camera and timestamp.

**AI times on this PC** (7,713 checks over four months, Intel UHD 630, a medium
YOLO model):

| | Checks | Median | 90th percentile | Slowest |
|---|---|---|---|---|
| All | 7,713 | 1.3 s | 2.9 s | 46.5 s |
| Something found | 1,977 | 2.1 s | 4.3 s | 46.5 s |
| Nothing found | 5,736 | 1.2 s | 1.8 s | 26.7 s |
| Busiest camera | 3,933 | 1.2 s | 2.3 s | 46.5 s |

No camera has a median over 2 s, so AI-001 at its planned default would be clean
here. "Something found" is slower because Blue Iris then runs more models. The
slowest checks (20–46 s) are rare and worth reporting separately.

All AI errors were in the first week (setup), none since. The old remote-AI
settings (`deepstack_*`) are unused: nothing listens on their port.

### Hardware decoding, decoder and clips

| Format | Level | Meaning |
|---|---|---|
| `HW decode could not start (N)` | 0 or 1 | Hardware decoding failed for a camera (the fallback the plan wanted to detect) |
| `Abandoning deadlocked decoder thread N N N` | 1 | A camera's decoder hung |
| `Intel video hardware detected` | 0 | At every start |
| `Clip: Cannot append; possibly corrupt` | 2 | A recording file could not be extended |
| `Clip: write error …`, `Clip: Unsupported hardware compression` | 2 | Recording write failures |
| `Signal: Out of memory` | 1 | A camera stream ran out of memory |
| `Frame time invalid: N N` | 1 | Bad timestamps from a camera |

### Database (new)

| Format | Object | Level | Count | Period |
|---|---|---|---|---|
| `AddToBIDB failed N` | camera | 2 | 6,187 | Late August to early November |
| `live.sem stuck` | App | 2 | 281 | Same |
| `DBRegenerate: could not obtain exclusive DB access N/N/N` | DB | 1 | 13 | Same |
| `DBCompact: started` / `DBCompact: OK` | DB | 0 | 93 each | Nightly at 2 am |

For about ten weeks Blue Iris could not add clips to its database. It stopped in
early November. A database check would have caught it the first day.

### Web logins

| Format | Object | Level | Meaning |
|---|---|---|---|
| `[<addr>]: Connected` | `Server` | 10 | A web connection opened |
| `[<addr>]: Login` | user name | 10 | Successful login |
| `[<addr>]: Logout, M:SS` | user name | 10 | Logout, with session length |
| `[<addr>]: AuthFailed {"auth-exempt":false,"reason":"no matching user/pw"}` | `Server` | 10 | **Failed login** (captured from a deliberate wrong password) |

`<addr>` is an IPv6-style address such as `[::ffff:192.0.2.10]`, `[::0001]`
(this PC) or `[::]`. The failed-login line carries a JSON reason and no user name,
so a check can count failures per address and tell local from remote ones without
storing names.

### Other useful lines

| Format | Meaning |
|---|---|
| `Restarted after unexpected shutdown (…)` | Blue Iris's own crash marker at start-up |
| `Started version …`, `Stopped` | Normal start and stop |
| `Security software detected: Windows Defender` | At start |
| `Missing Windows Security 'Virus & Threat Protection' process exclusion for BlueIris.exe` | Blue Iris's own exclusion check (useful evidence for SYS-003) |
| `Console: connected N`, `Remote Session Begins` | The console connected to the service |
| `Delete: over quota N/NGB, NGB free` | Storage folder at its limit (retention forecast) |

## Registry values

| Value | Seen | Meaning |
|---|---|---|
| `Clips\N\transcode` | 0 on every camera and profile | Direct-to-disc (confirmed on one camera by the user) |
| `ip_hwaccel` | 2 on every camera | Hardware decode off for the camera (confirmed by the user) |
| `Options\hwaccel` | 0 | Global hardware decode setting (probably off) |
| `gpu` | `any` | GPU choice for the camera |
| `Clips\N\dualstream` | 1 | Records both streams |
| `overlays` | 1 on two cameras, 0 on the rest | Overlays on (confirmed on one camera by the user). With Direct-to-disc, whether overlays cost CPU is not confirmed |
| `Options\Service`, `serviceun` | 1, an account name | Runs as a service under a named account (the guide's recommendation) |
| `AI\primarymodel`, `AI\gpuname`, `AI\preload` | model file, GPU name, 1 | The built-in AI's settings |

### Watchdog settings are per profile

A camera's `Watchdog` key can hold values directly, numbered subkeys `1` to `7`
(one per Blue Iris profile), or both. On this system:

| Camera | `Watchdog\timeout` | `Watchdog\1` … `7\timeout` |
|---|---|---|
| A | 10 | 30 in every profile |
| B | not set | 30 in every profile |
| Three others | 30 or 10 | not set |
| Two others | no Watchdog key | not set |

The user's Blue Iris settings show 30 seconds for camera A, which matches the
profile value, not the top-level 10. So when profile subkeys exist, the active
profile's value is what Blue Iris uses. The active profile is `profile` in the
API's `status` answer (1 here). The `Clips` key is laid out the same way.

CAM-003 in 0.1.x reads only the top-level value, so it reported camera A's
timeout as 10. That is a bug to fix: read the active profile's value when it
exists, and fall back to the top-level value.

## Processes and counters

* Two `BlueIris.exe` processes: the service (about 4 GB of memory) and the console
  window, which a logged-in user had open.
* The built-in AI runs **inside the service process**. It loads `onnxruntime.dll`
  and `DirectML.dll` on the Intel GPU. There is no separate AI process to watch;
  AI work shows up as BlueIris.exe GPU use.
* Counter sets `GPU Engine`, `GPU Process Memory`, `GPU Adapter Memory` and
  `GPU Local Adapter Memory` exist. In a 60-second sample, BlueIris.exe used no
  measurable GPU (hardware decode is off and no AI check ran then). The monitor
  must sample continuously to catch AI bursts.
* Service process: 46% of one CPU in total across 6 cores, about 4.3 GB private
  memory, 248 threads, 1,390 handles.

## Blue Iris 5 leftovers

None: one Blue Iris service, no Blue Iris scheduled tasks, no Blue Iris 5 folder,
nothing listening on the old remote-AI port. The uninstall entry shows an older
6.0.9.x version than the one running, which is normal after in-app updates.

## What this changes in the plan

1. Add **STB-007 "Blue Iris crashes soon after camera stream losses"** to the scan
   checks, with a per-camera breakdown. It is the strongest lead for this
   system's crashes.
2. Add **DB-001 "Blue Iris cannot write to its database"** from the database
   lines above.
3. Add log-based checks for `HW decode could not start`, deadlocked decoders,
   corrupt clips and AI errors, as monitor events and as scan findings.
4. Keep STB-006 and AI-001 as planned. Both are clean on this system.
5. The local AI is BlueIris.exe itself: the `perf` collector watches its GPU
   engines and memory, with no separate AI process.
6. A failed-login check (SEC-006) is buildable from the `AuthFailed` line. The
   overlays check waits for evidence of its cost.
