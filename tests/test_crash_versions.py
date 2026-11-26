"""STB-001 and STB-002 after a Blue Iris update: judged on the new version."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from bidoctor.analysis.logsummary import LogSummary
from bidoctor.discovery.events import Crash, History
from bidoctor.rules.engine import Context, Severity
from bidoctor.rules.stability import QUIET_MIN, crashes, same_signature, version_split

UPDATE = datetime(2026, 11, 22, 17, 43, tzinfo=UTC)


def crash(t, version="6.0.9.17", offset="d36ab2"):
    return Crash(
        t, version, "BlueIris.exe", "c0000005", offset.rjust(16, "0"), t - timedelta(hours=1)
    )


def ctx(crash_list, now, version="6.1.6.1", started=UPDATE):
    logs = LogSummary()
    if started:
        logs.version_first_started = {"6.0.9.17": UPDATE - timedelta(days=60),
                                      version: started.replace(tzinfo=None)}  # fmt: skip
    history = History(crash_list, [], [], [], None, None)
    return Context(
        bi=SimpleNamespace(version=version, cameras=[]), logs=logs, history=history, now=now, tz=UTC
    )


OLD = [crash(UPDATE - timedelta(hours=3 * i)) for i in range(1, 41)]  # every 3 hours


def test_no_crash_since_the_update_is_low_then_resolved():
    c = ctx(OLD, UPDATE + timedelta(hours=20))
    (f,) = crashes(c)
    assert f.severity == Severity.LOW
    assert f.summary.startswith("No Blue Iris crash since updating to 6.1.6.1 20 hours ago")
    assert "after 40 crashes on 6.0.9.17" in f.summary and "3 days" in f.summary
    assert any("first started" in e for e in f.evidence)
    assert list(same_signature(c)) == []  # the old version's location is not reported
    assert list(crashes(ctx(OLD, UPDATE + QUIET_MIN + timedelta(minutes=1)))) == []


def test_quiet_time_needed_grows_with_the_old_gap():
    sparse = [crash(UPDATE - timedelta(days=2 * i)) for i in range(1, 8)]  # every 2 days
    split = version_split(ctx(sparse, UPDATE + timedelta(days=1)), sparse)
    assert split.quiet_needed == timedelta(days=4)
    assert list(crashes(ctx(sparse, UPDATE + timedelta(days=3, hours=23))))  # not yet
    assert list(crashes(ctx(sparse, UPDATE + timedelta(days=4, hours=1)))) == []


def test_crashes_on_the_new_version_are_rated_on_their_own():
    new = [crash(UPDATE + timedelta(hours=h), "6.1.6.1", "1f4ee") for h in (5, 10, 15, 20, 30)]
    c = ctx(OLD + new, UPDATE + timedelta(days=2))
    (f,) = crashes(c)
    assert f.severity == Severity.HIGH  # 5 in 2 days
    assert "crashed 5 times since updating to 6.1.6.1" in f.summary
    assert "Since then: 5 crashes (2.5 per day)" in f.evidence
    (s,) = same_signature(c)
    assert "5 of 5 recent crashes (100%) at BlueIris.exe+0x1f4ee" in s.evidence[0]


def test_without_a_version_change_nothing_changes():
    c = ctx(OLD, UPDATE + timedelta(hours=1), version="6.0.9.17", started=None)
    (f,) = crashes(c)
    assert f.summary.startswith("BlueIris.exe crashed 40 times")
    assert list(same_signature(c))
    # The running version started before the whole window: no split either.
    early = ctx(OLD, UPDATE + timedelta(hours=1), started=UPDATE - timedelta(days=200))
    assert version_split(early, OLD) is None


def test_stb007_counts_only_the_running_version():
    from bidoctor.analysis.logsummary import CameraSignal
    from bidoctor.rules.stability import crash_after_dropout

    def ctx7(started):
        c = ctx(OLD, UPDATE + timedelta(hours=20), started=started)
        losses = [(x.time - timedelta(seconds=5)).replace(tzinfo=None) for x in OLD]
        losses += [(UPDATE + timedelta(hours=h)).replace(tzinfo=None) for h in (2, 5, 9)]
        c.logs.signal = {"gate": CameraSignal("gate", losses=losses)}
        c.logs.first = (UPDATE - timedelta(days=6)).replace(tzinfo=None)
        c.logs.last = (UPDATE + timedelta(hours=20)).replace(tzinfo=None)
        return c

    assert list(crash_after_dropout(ctx7(None)))  # no update: the old crashes count
    assert list(crash_after_dropout(ctx7(UPDATE))) == []  # updated, no crash since
