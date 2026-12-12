# Retired rule IDs

IDs of checks that were removed. They are never reused, so an old report's
`NET-001` always means the same thing as a new one's.

| ID | Check | Retired | Replaced by |
|---|---|---|---|
| [NET-002](NET-002.md) | Stream losses happen mostly in daylight | 0.2.0 | [NET-007](NET-007.md), stream losses at certain times of day (daylight is one of the patterns it finds) |
| [NET-005](NET-005.md) | Wired camera loses its stream | 0.5.0 | [NET-001](NET-001.md), with a lower limit for wired cameras (`wired_losses_per_day`) |
| [NET-006](NET-006.md) | Wi-Fi cameras drop far more than wired ones | 0.5.0 | A summary line at the top of the scan report |
