"""Blue Iris log files come in several encodings and with non-English camera names."""

from datetime import datetime

import pytest

from bidoctor.analysis.logsummary import summarize
from bidoctor.discovery import bilog

LINES = [
    "1\t11/05/2026 1:02:03.456 PM\tCaméra Allée\tSignal: main stream loss",
    "0\t11/05/2026 1:02:09.000 PM\tCaméra Allée\tSignal: restored",
    "1\t11/06/2026 11:59:59.999 PM\tGaragentür\tSignal: main stream loss",
    "0\t11/07/2026 12:00:00.000 AM\t前门\tSignal: main stream loss",
]


@pytest.mark.parametrize(
    "encoding,bom",
    [
        ("utf-8", b""),
        ("utf-8", b"\xef\xbb\xbf"),
        ("utf-16-le", b"\xff\xfe"),
        ("utf-16-be", b"\xfe\xff"),
    ],
)
def test_unicode_encodings(tmp_path, encoding, bom):
    p = tmp_path / "202611.txt"
    p.write_bytes(bom + "\r\n".join(LINES).encode(encoding))
    stats = bilog.LogStats()
    entries = list(bilog.read_log(p, stats))
    assert stats.errors == 0 and len(entries) == 4
    assert [e.obj for e in entries] == ["Caméra Allée", "Caméra Allée", "Garagentür", "前门"]
    assert entries[0].time == datetime(2026, 11, 5, 13, 2, 3, 456000)
    assert entries[2].time == datetime(2026, 11, 6, 23, 59, 59, 999000)
    assert entries[3].time == datetime(2026, 11, 7, 0, 0)


def test_windows_1252(tmp_path):
    p = tmp_path / "202611.txt"
    text = "\r\n".join(LINES[:3])  # Windows-1252 cannot hold the Chinese name
    p.write_bytes(text.encode("cp1252"))
    entries = list(bilog.read_log(p))
    assert [e.obj for e in entries] == ["Caméra Allée", "Caméra Allée", "Garagentür"]


def test_accented_camera_names_reach_the_summary(tmp_path):
    p = tmp_path / "202611.txt"
    p.write_bytes("\r\n".join(LINES).encode("utf-8"))
    s = summarize(bilog.read_log(p))
    assert len(s.signal["Caméra Allée"].losses) == 1
    assert len(s.signal["前门"].losses) == 1


def test_blank_lines_and_header_are_ignored(tmp_path):
    p = tmp_path / "202611.txt"
    p.write_text("Level\tTime\tObject\tMessage\n\n" + "\n".join(LINES) + "\n\n", encoding="utf-8")
    stats = bilog.LogStats()
    assert len(list(bilog.read_log(p, stats))) == 4
    assert stats.errors == 0 and stats.lines == 4


def test_year_boundary_files_are_read_in_order(tmp_path):
    (tmp_path / "202612.txt").write_text(
        "0\t12/31/2026 11:59:00.000 PM\tApp\tlast of the year", encoding="utf-8"
    )
    (tmp_path / "202701.txt").write_text(
        "0\t01/01/2027 12:01:00.000 AM\tApp\tfirst of the year", encoding="utf-8"
    )
    files = bilog.log_files(str(tmp_path / "%Y%m.txt"))
    assert [f.name for f in files] == ["202612.txt", "202701.txt"]
    times = [e.time for e in bilog.read_logs(files)]
    assert times == sorted(times)
