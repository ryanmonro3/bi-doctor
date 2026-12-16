# Design: stream losses at certain times of day (NET-007, replacing NET-002)

Status: **built** (0.2.0). What changed while building it is listed at the end.

## Why change NET-002

NET-002 asks one question: did a camera lose its stream mostly between dawn and dusk?
It reports daylight as the cause ("cameras send much more data in daylight") and
advises lowering the bitrate.

On the PC bi-doctor was developed on, the Wi-Fi cameras do lose their streams by
day, and NET-002 fires. The hourly data from the monitor (22-28 November 2026)
shows more than daylight:

| Hours | Wi-Fi cameras' ping loss | Ping time |
|---|---|---|
| 06:00-16:00 | 7-14% | about 150 ms |
| 17:00-05:00 | about 1-2% | about 35 ms |
| 01:00 and 03:00 | spikes: 117 and 157 stream losses for one camera, against about 10 in the hours either side | |

The block starts at 06:00 and ends at 17:00. At that PC's location this matches
civil dawn and dusk in late November, so daylight is a fair explanation there. (An
earlier draft of this page said the block ended hours before dusk; that assumed
the wrong sun times.) But NET-002 sees only part of the picture: it cannot report
the spikes at 01:00 and 03:00, which point to a scheduled job, and it does not
say that four Wi-Fi cameras rise and fall together, which points to a shared
cause. On a system whose pattern is in the evening, at night, or at one fixed
hour, NET-002 would say nothing at all.

The underlying idea is general and worth keeping: **when losses cluster at
certain times of day, the times say a lot about the cause.** NET-007 detects any
such clustering, describes its shape, and gives advice that fits the shape.
Daylight is one of the shapes.

## What NET-007 checks

**Input:** the stream losses (`Signal: … loss`) of each camera in the Blue Iris
log over the window (30 days), as NET-001 and NET-002 use now. Each loss is placed
in its **local clock hour** (0-23), so a schedule that follows the clock stays in
the same hour across a daylight-saving change. It works the same in the scan and
in the monitor. Location is optional: it is only needed to say whether a pattern
matches daylight.

**When a camera has a pattern:**

1. At least `min_losses` (30) losses in the window, on at least `min_days` (5)
   different days. A single bad day is not a daily pattern.
2. **Busy hours:** hours with at least twice the losses of a quiet hour (the
   camera's 25th-percentile hour) and at least a fifth of its worst hour. A single
   hour between two busy ones counts too when it is above the quiet level, so one
   quieter hour does not split a block. There is a pattern if the busy hours hold
   `busy_share` (75%) of the losses and there are at most `max_busy_hours` (16) of
   them. Losses spread evenly over the day are NET-001's finding, not this one.
3. **It recurs:** on at least 60% of the days with losses, most of that day's
   losses fall in the busy hours.

**The shape**, worked out from the busy hours (one finding can have several
parts):

| Shape | How it is recognised | What it says |
|---|---|---|
| **Block** | busy hours form one run of 3 hours or more (it may wrap past midnight) | "mostly between 06:00 and 17:00" |
| **Sharp edges** | in the hour just outside each end of the block, the loss rate is less than a third of the rate inside (`edge_ratio`, 3) | "starts and stops at fixed times" |
| **Spikes** | a busy hour standing on its own (a run of 1-2 hours) with at least 4 times a quiet hour's losses (`spike_ratio`, 4) | "and at 01:00 and 03:00" |
| **Follows daylight** | a location is known, and each end of the block is within an hour of the median civil dawn and dusk over the window | "follows daylight" |
| **Does not follow daylight** | a location is known, and an end of the block is 2 hours or more from dawn or dusk | "starts and stops at set times, not with daylight" |
| **Shared** | another camera's busy hours overlap this one's by at least half | "the same hours as Patio and Yard" |

Without a location, the daylight rows are left out and the evidence says so
("location not set: cannot compare with daylight; run bidoctor setup").

## What the finding says

Title: **"Stream losses happen at certain times of day"**. Severity: medium, like
NET-002. One finding per camera, keyed `NET-007@camera:<name>`.

Example, for the pattern above (the figures are illustrative):

> 81% of Garden's stream losses were between 06:00 and 17:00, or at 01:00 and 03:00.
> The losses start and stop at about the same times every day, and not with
> daylight, which points to something on a schedule. Patio, Yard and Gate show
> the same hours.

Evidence:

* Losses per hour as a small text bar chart (24 values), and the busy hours.
* On how many of the days the pattern held.
* The daylight comparison, or why it was not made.
* The other cameras with the same hours.

**The advice depends on the shape:**

* **Follows daylight:** what NET-002 advises now: lower the camera's bitrate or use
  a bitrate cap, improve the signal, and check the camera's day and night
  switching.
* **Block at set times:** look for something that runs on a timer during those
  hours near the camera or its access point (pumps, heaters, motors, other
  wireless devices), or for heavy use of the same Wi-Fi then. Try another Wi-Fi
  channel, and compare a day with the device turned off.
* **Spikes at fixed hours:** look for scheduled jobs at those times: a camera's or
  the router's automatic reboot, firmware checks, backups, or Windows tasks.
* **Shared by several cameras:** start with what they share: the access point,
  its channel or its power. One camera alone points to that camera or its
  position.

## Replacing NET-002

* NET-002 is retired (listed in `docs/rules/RETIRED.md`) and its ID is never
  reused. NET-007 takes over. Its daylight shape covers what NET-002 found, with
  a stricter test (the block must start and end near dawn and dusk).
* Muted NET-002 findings and `rules` settings for NET-002 stop matching. The scan
  notes already list `rules` entries that do nothing, and a note will say "NET-002
  was replaced by NET-007".
* SYS-001 (location against the time zone) stays: the daylight shape still
  depends on the location being right.
* Coverage: NET-007 needs the log. A missing location does not stop it; it only
  removes the daylight comparison, which the evidence says.

## Tests

Synthetic losses over 30 days for:

* the pattern above (a block from 06:00 to 17:00 plus spikes at 01:00 and 03:00):
  block, sharp edges, spikes, not daylight;
* a real daylight pattern (losses from dawn to dusk, edges moving with the
  season): follows daylight;
* an evening block (18:00-23:00) and a block that wraps past midnight (22:00-04:00);
* losses spread evenly: no finding;
* one very bad day and otherwise quiet: no finding (does not recur);
* a daylight-saving change inside the window: the block stays in the same clock
  hours;
* no location: shape without the daylight comparison;
* two cameras with the same hours, and one with different hours: "shared" only
  for the first two;
* thresholds changed with `bidoctor rules set NET-007 …`.

**Live check:** on the development PC, NET-007 should report the 06:00-17:00 block
with spikes, as not following daylight and shared by the Wi-Fi cameras, and say
nothing for the wired cameras.

## Settings

| Threshold | Default | Meaning |
|---|---|---|
| `min_losses` | 30 | Losses in the window before a camera is looked at |
| `min_days` | 5 | Different days with losses |
| `busy_share` | 75 | % of the losses the busy hours must hold |
| `max_busy_hours` | 16 | At most this many busy hours for a pattern |
| `edge_ratio` | 3 | How much lower the rate just outside a block must be for "sharp edges" |
| `spike_ratio` | 4 | Times a quiet hour's losses for a spike |

## Not in this change

* Day-of-week patterns (for example only on weekdays). Possible later with the
  same data, once there is a real case.
* Patterns in ping loss without stream losses. The monitor has the data. The trend
  checks of 0.6 (TRD-002) cover a link getting worse over weeks.

## As built

* **Busy hours by level, not by rank.** The first version took the hours with the
  most losses until they held 75%. On real data that split blocks at any quieter
  hour (10:00-13:00 and 14:00-17:00 for one block). Busy hours are now those well
  above a quiet hour, with one quieter hour inside a block filled in.
* **A quiet hour, not the median hour.** With a block of 11 hours plus two spikes,
  the median hour is itself inside the block, and nothing counted as busy (one
  camera on the development PC). The 25th-percentile hour is used instead, and a
  busy hour must also reach a fifth of the worst hour, so a few losses at night do
  not stretch a block.
* **At most 16 busy hours** (not 12), so a summer dawn-to-dusk block still fits.
* **"Points to a schedule" only when the block is clearly off dawn or dusk** (2
  hours or more). Sharp edges alone do not tell a schedule from daylight when the
  nights are quiet. In between, the finding says that either could explain it and
  gives both kinds of advice.
* **Not built:** ping loss per hour as evidence in the monitor. 0.6's trend checks and
  NET-003's hourly view of the monitor's pings cover most of it.

**Live check (30 days of the development PC's log):** the five Wi-Fi cameras are
reported and the two wired ones are not. Four follow daylight; one of them also has
spikes at 01:00 and 03:00; one starts at 04:00, two hours before dawn, and is
reported as a schedule. All five share the same hours.
