# Blue Iris JSON API: what a limited user can read

Measured on Blue Iris 6.0.9.17 with a limited (non-administrator) user, the kind
bi-doctor asks for. All commands were read-only. This page lists field names,
types and units only; no values from the test system.

Cross-checked against the Blue Iris 6 user guide (JSON interface section) and
UI3. Where the guide and the measurement differ, the measurement wins and the
difference is noted.

## Access

| Command | Limited user | Notes |
|---|---|---|
| `login` | yes | Two-step MD5 challenge; see `api/client.py`. |
| `status` | yes | System and disk status. |
| `camlist` | yes | One entry per camera, plus groups and cycles. |
| `alertlist` | yes | `camera: "index"` for all cameras. |
| `cliplist` | yes | `camera: "index"` for all cameras. |
| `camconfig` | **no** ("Access denied") | Needs administrator, even to read. |
| `sysconfig` | **no** | Needs administrator. |
| `log` | **no** | Needs administrator. bi-doctor keeps reading the log files instead. |

Consequence: the 0.2 monitor and the 0.4 analyzer must work from `status`,
`camlist`, the registry and the log files. Settings that exist only in
`camconfig` (for example motion settings) are read from the registry, or not at
all. bi-doctor will not ask for an administrator account to get them.

## `login` answer (`data`)

Booleans for the user's rights: `admin`, `audio`, `changeprofile`, `clipcreate`,
`clips`, `dio`, `lan`, `ptz`, `news`, `timelimits`. Numbers: `daylimit`,
`dayused`, `sessionlimit`, `streamlimit` (seconds), `latitude`, `longitude`.
Strings: `version`, `newversion`, `tzone`, `user`, `system name`, `support`.
Lists: `profiles`, `schedules`, `streams`, `sounds`, `www_sounds`.

`system name` and `user` are personal; bi-doctor does not keep them.
`newversion` could replace the registry check for available updates.

## `status`

| Field | Type | Meaning |
|---|---|---|
| `cpu` | number | Blue Iris CPU use, % |
| `gpu` | number | GPU use, % |
| `ram` | string | Blue Iris memory in bytes (string of digits) |
| `mem` | string | Blue Iris memory, formatted (e.g. "4.4GB") |
| `memphys` | string | Physical memory, formatted |
| `memload` | string | Windows memory load, e.g. "50%" |
| `uptime` | string | Blue Iris uptime, `d:hh:mm:ss` |
| `signal` | string | "0"/"1"/"2" overall signal state, as in UI3 |
| `warnings`, `alerts` | string | Counts as digit strings |
| `cxns` | number | Web connections |
| `profile` | number | Active profile |
| `schedule`, `lock` | string | Active schedule, schedule lock |
| `clips` | string | Summary line: file count, used/allocated GB, and the over-allocation figure per drive |
| `clipprocess` | string | Clip move/delete in progress, empty when idle |
| `bits` | number | Bit flags, meaning not documented |
| `time`, `tmessage` | string | Milliseconds since 1970 (UTC) as digit strings |
| `tzone` | string | Time zone |
| `dio` | list | Digital I/O states |
| `disks` | list | One per drive, see below |
| `folders` | list | One per storage folder slot, see below |

The field is spelled `disks` in the answer.

### `status.disks[]`

`disk` (drive, e.g. "E:"), `folders` (comma-separated folder names), and in
**megabytes**: `total`, `free`, `allocated` (sum of the folder limits on the
drive), `used` (space used by those folders). `error` is a number, 0 when fine.

Blue Iris's over-allocation figure, shown as e.g. "C: -26.3GB" in `clips` and in
its status window, is:

    free - (allocated - used)

This was confirmed against the live answer to within rounding. It is negative
when the folders may still grow beyond the free space. A live version of STO-001
can use it.

### `status.folders[]`

`name`, `clips` (file count), `age` (hours of the oldest file), and in megabytes
`used` and `allocated`. Unused folder slots appear with an empty `name`; skip
them.

## `camlist[]`

Groups and cycles are mixed in; they have a `group` list or a name starting with
`@`, and lack most camera fields (see `api/snapshot.is_group`).

Camera fields:

| Field | Type | Meaning |
|---|---|---|
| `optionValue` | string | Short name (stable key) |
| `optionDisplay` | string | Display name |
| `FPS`, `FPS2` | number | Current frame rate, main and sub stream |
| `BPS`, `BPS2` | number | Current data rate, main and sub stream, in **bytes** per second. Checked against retention: on a system recording both streams of every camera, the sum (1.85 MB/s) fills the 900 GB New folder in 5.8 days, and the log shows Blue Iris deleting files about 5.5 days old. Bits per second would give 46 days. |
| `width`, `height` | number | Main stream size |
| `width2`, `height2` | number | Sub stream size. Equal to the main size when the sub stream is the same as the main. |
| `nNoSignal` | number | No-signal events since Blue Iris started |
| `nTriggers`, `nClips`, `nAlerts`, `newalerts` | number | Counts since start |
| `isEnabled`, `isOnline`, `isNoSignal`, `isPaused`, `isRecording`, `isTriggered`, `isMotion`, `isAlerting`, `isYellow`, `isManRec`, `isClone`, `isCloneMaster`, `active`, `hidden`, `audio`, `ptz`, `ptzdirect`, `webcast`, `tempfull`, `admin` | bool | State flags |
| `error` | string | Last error text, empty when fine |
| `alertutc` | number | Last alert, seconds since 1970 (UTC) |
| `lastalert` | number | Database record id of the last alert, not a time |
| `type` | number | Camera type (4 = network camera here) |
| `pause`, `lock`, `profile`, `profiles`, `number`, `color`, `ManRecElapsed`, `ManRecLimit` | number | Other state |
| `notes` | string | User notes (personal) |

Not available from `camlist`: key-frame interval, codec, profile (main/high),
stream buffer, and the max frame rate. The max frame rate comes from the
registry (`interval`). Key-frame checks recommended by the guide (0.25-1.00)
cannot be made by a limited user; the 0.4 analyzer leaves them out or reads
them from the registry if a reliable value is found there.

## `alertlist[]` and `cliplist[]`

Both: `camera`, `date` (seconds since 1970, UTC), `msec` (duration), `flags`,
`color`, `file`, `path`, `filesize` (formatted string), `res` (resolution
string), `offset`. `alertlist` adds `clip`, `memo` (AI labels, personal),
`zones`, and `newalerts`/`newalerttime` on some entries. `cliplist` adds
`filetype`.

`memo`, `file` and `path` can contain personal details and are not stored.
Counts per camera and hour are enough for incidents and the daily report.
