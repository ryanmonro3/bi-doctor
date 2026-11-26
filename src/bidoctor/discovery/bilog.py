"""Read Blue Iris log files (Status > Log > Save to file).

Each line is tab separated: ``level <TAB> time <TAB> object <TAB> message``. The
time uses the PC's regional format, so the format is detected per file by
sampling lines and preferring the candidate that agrees with the month in the
file name (``%Y%m.txt``, the Blue Iris default).
"""

from __future__ import annotations

import glob
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Candidate time formats, most common first.
FORMATS = (
    "%m/%d/%Y %I:%M:%S.%f %p",  # US
    "%m/%d/%Y %I:%M:%S %p",
    "%d/%m/%Y %H:%M:%S.%f",  # UK, FR, ES ...
    "%d/%m/%Y %H:%M:%S",
    "%d.%m.%Y %H:%M:%S.%f",  # DE, CH, RU ...
    "%d.%m.%Y %H:%M:%S",
    "%Y-%m-%d %H:%M:%S.%f",  # ISO, SE, CA ...
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S.%f",  # JP, ZA ...
    "%Y/%m/%d %H:%M:%S",
    "%m/%d/%Y %H:%M:%S.%f",  # US with 24-hour clock
    "%m/%d/%Y %H:%M:%S",
    "%d/%m/%Y %I:%M:%S.%f %p",  # AU/IN with AM/PM
    "%d/%m/%Y %I:%M:%S %p",
    "%d-%m-%Y %H:%M:%S.%f",  # NL
    "%d-%m-%Y %H:%M:%S",
)

_FILE_MONTH = re.compile(r"(?<!\d)(20\d{2})(0[1-9]|1[0-2])(?!\d)")


@dataclass(frozen=True)
class LogEntry:
    level: int | None
    time: datetime
    obj: str
    message: str


@dataclass
class LogStats:
    files: int = 0
    lines: int = 0
    parsed: int = 0
    errors: int = 0
    formats: dict[str, str] = field(default_factory=dict)  # file name -> format
    first: datetime | None = None
    last: datetime | None = None
    error_samples: list[str] = field(default_factory=list)


# Longest message and object name kept from a log line. Blue Iris's own lines are far
# shorter; login lines carry text from the internet, so a hostile line is cut here before
# any pattern sees it.
MAX_MESSAGE = 1000
MAX_OBJECT = 100


def split_lines(text: str) -> list[str]:
    """Lines split on newlines only. str.splitlines() also splits on characters such as
    U+2028 and \x1c, which would let text inside one line (a user name in a login line)
    start a forged line."""
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in text.split("\n")]
    return lines[:-1] if lines and lines[-1] == "" else lines


def split_line(line: str) -> tuple[str, str, str, str] | None:
    parts = line.rstrip("\r\n").split("\t")
    if len(parts) < 4:
        return None
    level, when, obj = parts[0], parts[1], parts[2]
    message = "\t".join(parts[3:]).strip()[:MAX_MESSAGE]
    return level.strip()[:8], when.strip()[:40], obj.strip()[:MAX_OBJECT], message


def _parse_time(text: str, fmt: str) -> datetime | None:
    try:
        return datetime.strptime(text, fmt)
    except ValueError:
        return None


def file_month(path: str | Path) -> tuple[int, int] | None:
    m = _FILE_MONTH.search(Path(path).name)
    return (int(m.group(1)), int(m.group(2))) if m else None


def detect_format(times: list[str], month: tuple[int, int] | None = None) -> str | None:
    """Pick the format that parses the most samples (ties broken by the file's month)."""
    best: tuple[int, int, int] | None = None
    best_fmt = None
    for order, fmt in enumerate(FORMATS):
        parsed = [d for d in (_parse_time(t, fmt) for t in times) if d]
        if not parsed:
            continue
        agree = sum(1 for d in parsed if month and (d.year, d.month) == month)
        score = (len(parsed), agree, -order)
        if best is None or score > best:
            best, best_fmt = score, fmt
    return best_fmt


def _read_lines(path: Path) -> list[str]:
    data = path.read_bytes()
    for enc in (
        ("utf-8-sig", "utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",)
    ):
        try:
            return split_lines(data.decode(enc))
        except UnicodeDecodeError:
            continue
    return split_lines(data.decode("cp1252", errors="replace"))


def read_log(path: str | Path, stats: LogStats | None = None) -> Iterator[LogEntry]:
    """Yield entries from one log file. Unparseable lines are counted in ``stats``."""
    path = Path(path)
    stats = stats if stats is not None else LogStats()
    lines = _read_lines(path)
    stats.files += 1
    rows = []
    for line in lines:
        if not line.strip():
            continue
        stats.lines += 1
        parts = split_line(line)
        if parts is None or parts[1].lower() == "time":
            if parts is None:
                _error(stats, line)
            else:
                stats.lines -= 1  # header line
            continue
        rows.append(parts)

    fmt = detect_format([r[1] for r in rows[:200]], file_month(path))
    if fmt is None:
        for r in rows:
            _error(stats, "\t".join(r))
        return
    stats.formats[path.name] = fmt
    for level, when, obj, message in rows:
        t = _parse_time(when, fmt)
        if t is None:
            _error(stats, f"{level}\t{when}\t{obj}\t{message}")
            continue
        stats.parsed += 1
        stats.first = t if stats.first is None or t < stats.first else stats.first
        stats.last = t if stats.last is None or t > stats.last else stats.last
        lvl = int(level) if level.isdigit() else None
        yield LogEntry(lvl, t, obj, message)


def _error(stats: LogStats, line: str) -> None:
    stats.errors += 1
    if len(stats.error_samples) < 5:
        stats.error_samples.append(line[:200])


def log_files(pattern: str | None, fallback_dir: str = r"C:\BlueIris\log") -> list[Path]:
    """Files matching Blue Iris's LogPath pattern (e.g. ``c:\\BlueIris\\log\\%Y%m.txt``)."""
    if pattern:
        folder = str(Path(pattern).parent)
        name = re.sub(r"%[A-Za-z]", "*", Path(pattern).name)
    else:
        folder, name = fallback_dir, "*.txt"
    files = [Path(p) for p in glob.glob(str(Path(folder) / name))]
    return sorted(
        (f for f in files if f.is_file()), key=lambda f: (file_month(f) or (0, 0), f.name)
    )


def read_logs(paths: list[Path], stats: LogStats | None = None) -> Iterator[LogEntry]:
    stats = stats if stats is not None else LogStats()
    for p in paths:
        yield from read_log(p, stats)
