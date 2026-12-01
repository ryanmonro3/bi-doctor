"""Following the Blue Iris log: positions, month change, formats, and what is kept."""

import json
from datetime import datetime, timedelta, tzinfo

from bidoctor.monitor.collectors.bilog import BilogCollector
from bidoctor.monitor.runtime import Reading
from bidoctor.monitor.store import Event

OUTSIDE = "8.8.4.4"


def line(level, when, obj, msg):
    """A log line as Blue Iris writes it on a US-format PC."""
    day = f"{when.month}/{when.day}/{when.year}"
    clock = f"{when.hour % 12 or 12}:{when:%M:%S}.{when.microsecond // 1000:03d} {when:%p}"
    return f"{str(level).ljust(2)}\t{day} {clock}\t{obj.ljust(20)}\t{msg}\n"


T = datetime(2026, 11, 22, 14, 30, 5, 123000)


def write(path, *rows, encoding="utf-8"):
    with path.open("a", encoding=encoding, newline="") as f:
        for r in rows:
            f.write(line(*r))


def collector(tmp_path):
    return BilogCollector(str(tmp_path / "%Y%m.txt"), {"gate", "deck"})


def events(records):
    return [(r.kind, r.subject_key, r.data) for r in records if isinstance(r, Event)]


def test_starts_at_the_end_then_reads_new_lines(tmp_path):
    log = tmp_path / "202611.txt"
    write(log, (0, T, "gate", "Signal: main stream loss"))  # history: not read
    c = collector(tmp_path)
    assert c.collect(0) == []
    write(
        log,
        (0, T, "gate", "Signal: main stream loss"),
        (1, T, "gate", "Signal: network retry"),
        (1, T, "gate", "Signal: network retry"),
        (4, T, "gate", "Signal: restored"),
        (9, T, "deck", "AI: [Faces] unknown:0% [1,2 3,4] 1500ms"),
        (9, T, "deck", "AI: [Objects] person:91% [1,2 3,4] 1500ms"),
        (9, T.replace(second=40), "deck", "Trigger: Alert canceled [nothing found] 900ms"),
        (2, T, "App", "Restarted after unexpected shutdown (6.0.9.17/1/2)"),
        (2, T, "gate", "AddToBIDB failed 5"),
        (0, T, "gate", "HW decode could not start (-12)"),
        (10, T, "someuser", "[::0001]: Login"),
        (10, T, "Server", f'[::ffff:{OUTSIDE}]: AuthFailed {{"auth-exempt":false}}'),
        (0, T, "New", "Delete: over quota 900.3/900.0GB, 30.9GB free"),
        (0, T, "New", "Delete: nothing to do [898.9/900.0GB, 32.3GB free]"),
    )
    out = c.collect(10)
    got = events(out)
    assert ("stream_loss", "camera:gate", {"line": "Signal: main stream loss"}) in got
    assert ("reconnected", "camera:gate", {}) in got
    assert [g for g in got if g[0] == "ai_check"] == [
        ("ai_check", "camera:deck", {"ms": 1500, "found": True}),  # Faces + Objects = one check
        ("ai_check", "camera:deck", {"ms": 900, "found": False}),
    ]
    assert ("bi_restarted_after_crash", "", {"version": "6.0.9.17", "object": "App"}) in got
    assert ("db_issue", "camera:gate", {"kind": "add_failed"}) in got
    assert ("decoder_issue", "camera:gate", {"kind": "hw_decode_failed"}) in got
    assert not [g for g in got if g[0] == "login"]  # counted per minute, not stored one by one
    logins = {(r.series.subject_key, r.series.metric) for r in out if isinstance(r, Reading)}
    assert ("where:this_PC", "logins_ok") in logins
    assert ("where:outside", "logins_failed") in logins
    text = json.dumps(
        [[r.series.subject_key, r.series.metric] for r in out if isinstance(r, Reading)]
    )
    assert "someuser" not in text and OUTSIDE not in text
    assert ("folder_over_quota", "folder:new", {}) in got
    retries = [r for r in out if isinstance(r, Reading) and r.series.metric == "retries"]
    assert len(retries) == 2 and retries[0].series.subject_key == "camera:gate"
    ai = [r for r in out if isinstance(r, Reading) and r.series.metric == "ai_ms"]
    assert [r.value for r in ai] == [1500.0, 900.0]
    assert abs(retries[0].ts - T.timestamp()) < 1  # local log time to UTC seconds
    text = json.dumps([e for e in got])
    assert "someuser" not in text and OUTSIDE not in text  # no names, no addresses
    assert c.collect(20) == []  # nothing new


def test_incomplete_lines_wait_and_positions_resume(tmp_path):
    log = tmp_path / "202611.txt"
    log.write_text("")
    c = collector(tmp_path)
    c.collect(0)
    full = line(0, T, "gate", "Signal: main stream loss")
    with log.open("a", newline="") as f:
        f.write(full[:20])  # Blue Iris is in the middle of writing a line
    assert c.collect(10) == []
    with log.open("a", newline="") as f:
        f.write(full[20:])
    assert [e[0] for e in events(c.collect(20))] == ["stream_loss"]
    saved = c.state()
    write(log, (4, T, "gate", "Signal: restored"))
    again = collector(tmp_path)
    again.restore(saved)
    assert [e[0] for e in events(again.collect(30))] == ["reconnected"]  # nothing lost or repeated


def test_month_change_finishes_the_old_file_first(tmp_path):
    nov, dec = tmp_path / "202611.txt", tmp_path / "202612.txt"
    write(nov, (0, T, "gate", "Signal: main stream loss"))
    c = collector(tmp_path)
    c.collect(0)
    write(nov, (4, T, "gate", "Signal: restored"))
    write(dec, (0, datetime(2026, 12, 1, 0, 0, 1), "deck", "Signal: main stream loss"))
    got = events(c.collect(10))
    assert [(k, s) for k, s, _ in got] == [
        ("reconnected", "camera:gate"),
        ("stream_loss", "camera:deck"),
    ]
    assert c.file == "202612.txt"


def test_a_replaced_file_starts_again_and_utf16_is_read(tmp_path):
    log = tmp_path / "202611.txt"
    write(log, *[(0, T, "gate", "Signal: main stream loss")] * 5)
    c = collector(tmp_path)
    c.collect(0)
    log.write_bytes(b"")  # replaced by a shorter file
    with log.open("w", encoding="utf-16", newline="") as f:  # with a byte-order mark
        f.write(line(0, T, "gate", "Signal: main stream loss"))
    got = events(c.collect(10))
    assert [e[0] for e in got] == ["log_gap", "stream_loss"]  # the replacement is recorded
    assert got[0][2]["reason"] == "file replaced"
    assert c.encoding == "utf-16-le"


def test_no_log_files_yet(tmp_path):
    assert collector(tmp_path).collect(0) == []


def test_hostile_login_line_cannot_forge_a_line(tmp_path):
    log = tmp_path / "202611.txt"
    write(log, (0, T, "gate", "Signal: main stream loss"))
    c = collector(tmp_path)
    c.collect(0)
    forged = line(2, T, "App", "Restarted after unexpected shutdown (9.9.9.9)").rstrip("\n")
    for sep in ("\u2028", "\x1c", "\x85", "\r"):
        write(log, (10, T, "Server", f"[::ffff:{OUTSIDE}]: AuthFailed name{sep}{forged}"))
    got = events(c.collect(10))
    assert not [g for g in got if g[0] == "bi_restarted_after_crash"]


def test_overlong_line_is_skipped_not_stuck(tmp_path, monkeypatch):
    import bidoctor.monitor.collectors.bilog as mod

    monkeypatch.setattr(mod, "MAX_READ", 4096)
    log = tmp_path / "202611.txt"
    write(log, (0, T, "gate", "Signal: main stream loss"))
    c = collector(tmp_path)
    c.collect(0)
    with log.open("a", encoding="utf-8", newline="") as f:
        f.write("0 \t" + "x" * 10_000 + "\n")  # one line longer than a whole read
    write(log, (0, T, "gate", "Signal: main stream loss"))
    seen = []
    for i in range(6):
        seen += events(c.collect(10 + i))
    assert ("stream_loss", "camera:gate", {"line": "Signal: main stream loss"}) in seen


def test_long_messages_are_cut():
    from bidoctor.discovery.bilog import MAX_MESSAGE, split_line

    parts = split_line("0 \t11/22/2026 2:30:05.123 PM\tgate\t" + "AI: " + "1" * 50_000 + " ms")
    assert len(parts[3]) == MAX_MESSAGE


def test_month_change_drains_a_backlog_larger_than_one_read(tmp_path, monkeypatch):
    import bidoctor.monitor.collectors.bilog as mod

    monkeypatch.setattr(mod, "MAX_READ", 2048)  # a few lines per batch
    monkeypatch.setattr(mod, "MAX_BATCHES", 3)
    old, new = tmp_path / "202611.txt", tmp_path / "202612.txt"
    write(old, (0, T, "gate", "Signal: main stream loss"))
    c = collector(tmp_path)
    c.collect(0)
    write(old, *[(0, T, "gate", "Signal: main stream loss")] * 200)  # ~16 KB backlog
    write(new, (0, T, "deck", "Signal: main stream loss"))
    seen = []
    for i in range(20):
        seen += [e for e in events(c.collect(10 + i)) if e[0] == "stream_loss"]
    gate = [e for e in seen if e[1] == "camera:gate"]
    deck = [e for e in seen if e[1] == "camera:deck"]
    assert len(gate) == 200 and len(deck) == 1  # every old line, then the new file
    assert c.file == "202612.txt"


def test_same_name_replacement_by_a_larger_file_is_noticed(tmp_path):
    log = tmp_path / "202611.txt"
    write(log, (0, T, "gate", "Signal: main stream loss"))
    c = collector(tmp_path)
    c.collect(0)
    log.unlink()  # a new file under the same name, larger than the old position
    write(log, *[(0, T, "deck", "Signal: main stream loss")] * 30)
    got = events(c.collect(10))
    assert got[0][0] == "log_gap" and got[0][2]["reason"] == "file replaced"
    assert len([e for e in got if e[0] == "stream_loss"]) == 30  # read from the start


def test_partial_line_waits_and_the_header_is_read_without_the_whole_file(tmp_path, monkeypatch):
    log = tmp_path / "202611.txt"
    write(log, (0, T, "gate", "Signal: main stream loss"))
    c = collector(tmp_path)
    c.collect(0)
    full = line(0, T, "gate", "Signal: main stream loss")
    with log.open("a", encoding="utf-8", newline="") as f:
        f.write(full[:20])
    assert events(c.collect(10)) == []  # not finished yet
    with log.open("a", encoding="utf-8", newline="") as f:
        f.write(full[20:])
    assert [e[0] for e in events(c.collect(20))] == ["stream_loss"]
    from pathlib import Path

    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(AssertionError))
    c._switch(log, at_end=True)  # must not read the whole file


class Eastern2026(tzinfo):
    """US Eastern for 2026, without the tz database (Windows Python has none): daylight
    saving ends at 02:00 on 1 November, so 01:00-02:00 happens twice. ``fold`` picks the
    occurrence, as Python's own zones do."""

    def utcoffset(self, dt):
        naive = dt.replace(tzinfo=None, fold=0)
        start, end = datetime(2026, 3, 8, 2), datetime(2026, 11, 1, 1)
        if start <= naive < end:
            return timedelta(hours=-4)
        if end <= naive < end + timedelta(hours=1):
            return timedelta(hours=-5 if dt.fold else -4)
        return timedelta(hours=-5)

    def dst(self, dt):
        return self.utcoffset(dt) + timedelta(hours=5)

    def tzname(self, dt):
        return "EDT" if self.dst(dt) else "EST"


EASTERN = Eastern2026()


def dst_collector(tmp_path):
    return BilogCollector(str(tmp_path / "%Y%m.txt"), {"gate", "deck"}, tz=EASTERN)


def loss_times(records):
    return [r.ts for r in records if isinstance(r, Event) and r.kind == "stream_loss"]


def test_the_repeated_hour_when_daylight_saving_ends(tmp_path):
    log = tmp_path / "202611.txt"
    write(log, (0, datetime(2026, 11, 1, 0, 50), "gate", "Signal: main stream loss"))
    c = dst_collector(tmp_path)
    c.collect(0)
    write(
        log,
        (0, datetime(2026, 11, 1, 1, 40), "gate", "Signal: main stream loss"),  # first 01:40
        (0, datetime(2026, 11, 1, 1, 10), "gate", "Signal: main stream loss"),  # second 01:10
        (0, datetime(2026, 11, 1, 1, 20), "gate", "Signal: main stream loss"),
        (0, datetime(2026, 11, 1, 2, 5), "gate", "Signal: main stream loss"),  # after it
    )
    ts = loss_times(c.collect(10))
    first_0140 = datetime(2026, 11, 1, 1, 40, tzinfo=EASTERN).timestamp()
    assert ts[0] == first_0140
    assert ts == sorted(ts) and ts[1] - ts[0] == 30 * 60  # 01:10 EST is 30 min after 01:40 EDT
    assert ts[2] - ts[1] == 10 * 60 and ts[3] - ts[2] == 45 * 60


def test_a_restart_inside_the_repeated_hour_keeps_counting_its_second_occurrence(tmp_path):
    log = tmp_path / "202611.txt"
    write(log, (0, datetime(2026, 11, 1, 0, 50), "gate", "Signal: main stream loss"))
    c = dst_collector(tmp_path)
    c.collect(0)
    write(
        log,
        (0, datetime(2026, 11, 1, 1, 40), "gate", "Signal: main stream loss"),  # first 01:40
        (0, datetime(2026, 11, 1, 1, 10), "gate", "Signal: main stream loss"),  # second 01:10
    )
    (_, second_0110) = loss_times(c.collect(10))
    saved = json.loads(json.dumps(c.state()))  # the heartbeat stores it as JSON
    again = dst_collector(tmp_path)  # the monitor restarted (a reboot, an upgrade)
    again.restore(saved)
    write(log, (0, datetime(2026, 11, 1, 1, 20), "gate", "Signal: main stream loss"))
    (ts,) = loss_times(again.collect(20))
    assert ts - second_0110 == 10 * 60  # still the second 01:20, not an hour earlier


def test_an_old_saved_state_without_the_last_time_still_loads(tmp_path):
    c = dst_collector(tmp_path)
    c.restore({"file": str(tmp_path / "202611.txt"), "offset": 0, "fmt": None})
    assert c._last_local is None
    c.restore({"file": str(tmp_path / "202611.txt"), "offset": 0, "last_local": ["junk", 1]})
    assert c._last_local is None
