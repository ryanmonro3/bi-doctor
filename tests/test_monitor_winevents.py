"""Windows event-log collector, replaying real-format events from the test fixture."""

import re
from datetime import UTC, datetime
from pathlib import Path

from bidoctor.discovery.events import Event as WinEvent
from bidoctor.monitor.collectors.winevents import WinEventsCollector, classify

FIX = Path(__file__).parent / "fixtures" / "bi6" / "events.xml"
_RECORD = re.compile(r"<EventRecordID>(\d+)</EventRecordID>")
_CHANNEL = re.compile(r"<Channel>([^<]+)</Channel>")


class FakeWevtutil:
    """Answers wevtutil queries from a list of raw <Event> elements."""

    def __init__(self, raw_events):
        self.events = [(int(_RECORD.search(x)[1]), _CHANNEL.search(x)[1], x) for x in raw_events]

    def __call__(self, channel, query, count, newest_first):
        rows = sorted((r for r in self.events if r[1] == channel), key=lambda r: r[0])
        m = re.search(r"EventRecordID>(\d+)", query)
        if m:
            rows = [r for r in rows if r[0] > int(m.group(1))]
        if newest_first:
            rows = rows[::-1]
        return "<Events>" + "".join(r[2] for r in rows[:count]) + "</Events>"


def fixture_events():
    text = FIX.read_text(encoding="utf-8-sig")
    return ["<Event " + part for part in text.split("<Event ")[1:]]


def test_only_new_records_are_read_and_crashes_are_described():
    raw = fixture_events()
    newest_app = max(int(_RECORD.search(x)[1]) for x in raw if "<Channel>Application<" in x)
    first, later = [x for x in raw if int(_RECORD.search(x)[1]) < newest_app - 300], raw
    wev = FakeWevtutil(first)
    c = WinEventsCollector(wev)
    assert c.collect(0) == []  # first start: from the newest record on
    wev.events = FakeWevtutil(later).events  # more events arrived
    crashes = [e for e in c.collect(60) if e.kind == "crash"]
    assert crashes and all(e.source == "winevents" for e in crashes)
    newest = max(crashes, key=lambda e: e.ts)
    assert newest.data["signature"] == "BlueIris.exe+0xd36ab2 (c0000005)"
    assert newest.data["version"] == "6.0.9.17"
    assert newest.data["uptime_s"] > 0
    assert newest.ts == int(datetime(2026, 11, 21, 19, 53, 2, tzinfo=UTC).timestamp())
    assert c.collect(120) == []  # nothing new
    assert c.state()["last"]["Application"] == newest_app


def test_a_cleared_log_starts_numbering_again():
    raw = fixture_events()
    c = WinEventsCollector(FakeWevtutil(raw))
    c.collect(0)
    assert c.last["Application"] > 0
    c.wevtutil = FakeWevtutil([])  # cleared: nothing newer, and the newest is lower
    c.collect(60)
    assert c.last["Application"] == 0


def ev(provider, event_id, level=2, channel="System", **data):
    return WinEvent(
        channel, provider, event_id, 1, datetime(2026, 11, 22, tzinfo=UTC), data, (), level
    )


def test_classify_the_events_that_matter():
    assert classify(ev("Microsoft-Windows-WHEA-Logger", 18, 2)) == ("hardware_error", {"event": 18})
    assert classify(ev("Microsoft-Windows-WHEA-Logger", 17, 3))[0] == "hardware_corrected"
    assert classify(ev("Display", 4101, 3)) == ("display_reset", {})
    assert classify(ev("disk", 7, 2))[0] == "disk_error"
    assert classify(ev("Microsoft-Windows-Ntfs", 98, 4)) is None  # "volume is healthy"
    assert classify(ev("Microsoft-Windows-Kernel-Power", 41, 1)) == (
        "unexpected_shutdown",
        {"event": 41},
    )
    assert classify(ev("EventLog", 6005, 4)) == ("boot", {})
    assert classify(ev("User32", 1074, 4))[0] == "planned_shutdown"
    restart = ev("Service Control Manager", 7031, 2, param1="Blue Iris Service")
    assert classify(restart) == ("service_restart", {})
    other = ev("Service Control Manager", 7031, 2, param1="Some Other Service")
    assert classify(other) is None
    assert (
        classify(ev("Application Error", 1000, 2, channel="Application", AppName="other.exe"))
        is None
    )
