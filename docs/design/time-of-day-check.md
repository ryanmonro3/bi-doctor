# Design: stream losses at certain times of day (NET-007, replacing NET-002)

Status: **proposed**, for review before it is built.

## Why change NET-002

NET-002 asks one question: did a camera lose its stream mostly between dawn and dusk?
It reports daylight as the cause ("cameras send much more data in daylight") and
advises lowering the bitrate.

On the PC bi-doctor was developed on, the Wi-Fi cameras do lose their streams by
day, and NET-002 fires. But the hourly data from the monitor (22-28 November 2026)
shows a different pattern:

| Hours | Wi-Fi cameras' ping loss | Ping time |
|---|---|---|
| 06:00-16:00 | 7-14% | about 150 ms |
| 17:00-05:00 | about 1-2% | about 35 ms |
| 01:00 and 03:00 | spikes: 117 and 157 stream losses for one camera, against about 10 in the hours either side | |

The bad block starts sharply at 06:00 and ends sharply at 17:00, hours before dusk,
and four Wi-Fi cameras rise and fall together. That looks like something on a
timer, or a shared link, not daylight. The check fired by luck, and its advice
points the wrong way. On a system whose pattern is in the evening, at night, or at
one fixed hour, NET-002 would say nothing at all.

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
2. **Busy hours:** take hours in order of their loss counts until they hold
   `busy_share` (75%) of the losses. There is a pattern if that takes at most
   `max_busy_hours` (12) hours. Losses spread evenly over the day are NET-001's
   finding, not this one.
3. **It recurs:** on at least 60% of the days with losses, most of that day's
   losses fall in the busy hours.

**The shape**, worked out from the busy hours (one finding can have several
parts):

| Shape | How it is recognised | What it says |
|---|---|---|
| **Block** | busy hours form one run of 3 hours or more (it may wrap past midnight) | "mostly between 06:00 and 17:00" |
| **Sharp edges** | in the hour just outside each end of the block, the loss rate is less than a third of the rate inside (`edge_ratio`, 3) | "starts and stops at fixed times" |
| **Spikes** | a busy hour standing on its own (a run of 1-2 hours) with at least 4 times the median hour's losses (`spike_ratio`, 4) | "and at 01:00 and 03:00" |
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
* In the monitor, when the store has it: ping loss and ping time per hour for the
  same camera, which shows whether the link itself is worse in those hours.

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
| `max_busy_hours` | 12 | At most this many busy hours for a pattern |
| `edge_ratio` | 3 | How much lower the rate just outside a block must be for "sharp edges" |
| `spike_ratio` | 4 | Times the median hour for a spike |

## Not in this change

* Day-of-week patterns (for example only on weekdays). Possible later with the
  same data, once there is a real case.
* Patterns in ping loss without stream losses. The monitor has the data. This
  belongs to the trend analysis planned for 0.4.
