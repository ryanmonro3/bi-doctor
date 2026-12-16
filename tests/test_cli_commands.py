"""Every command's exit code and the messages shortcut users see.

Exit codes: 0 success, 1 something went wrong (with a message), 2 not available yet
or bad arguments (argparse), 130 interrupted with Ctrl+C.
"""

from pathlib import Path

import pytest

from bidoctor.cli import main as cli
from bidoctor.cli.main import PLANNED, build_parser, main

FIX = Path(__file__).parent / "fixtures" / "bi6"
FIXTURE_ARGS = [
    "--registry", str(FIX / "registry.json"),
    "--log-dir", str(FIX / "log"),
    "--events", str(FIX / "events.xml"),
    "--sysinfo", str(FIX / "sysinfo.json"),
    "--tz-offset", "-300",
]  # fmt: skip


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Commands write to a temporary data folder, never the real one."""
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user"))
    return tmp_path


def test_every_command_has_help():
    parser = build_parser()
    sub = next(a for a in parser._actions if a.dest == "command")
    names = set(sub.choices)
    expected = {"selftest", "scan", "setup", "open", "rules", "discover",
                "set-credentials", "api-probe", "mute", "unmute", "monitor", "note",
                "report", "dashboard", "compare", "app", *PLANNED}  # fmt: skip
    assert names == expected
    helps = {a.dest: a.help for a in sub._choices_actions}
    assert set(helps) == names
    assert all(h and len(h) > 10 for h in helps.values()), helps


def test_scan_on_fixture_succeeds_and_writes_report(capsys, isolated_home):
    assert main(["scan", "--no-network", *FIXTURE_ARGS]) == 0
    out = capsys.readouterr().out
    assert "Found " in out and "Full report:" in out
    reports = list((isolated_home / "reports").glob("scan-*/findings.html"))
    assert len(reports) == 1


def test_scan_json_is_quiet_and_parseable(capsys):
    import json

    assert main(["scan", "--no-network", "--json", *FIXTURE_ARGS]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["schema"] == "bi-doctor/findings"


def test_scan_without_blue_iris_says_so(capsys, tmp_path):
    missing = tmp_path / "nope.json"
    assert main(["scan", "--no-network", "--registry", str(missing)]) == 1
    err = capsys.readouterr().err
    assert "failed" in err or "not found" in err.lower()


def test_permission_error_gives_admin_hint(capsys, monkeypatch):
    import bidoctor.core.scan as scan_mod

    def denied(*a, **k):
        raise PermissionError("Access is denied")

    monkeypatch.setattr(scan_mod, "run_scan", denied)
    assert main(["scan", "--no-network"]) == 1
    assert "administrator" in capsys.readouterr().err


def test_unexpected_error_is_one_line_not_a_traceback(capsys, monkeypatch):
    import bidoctor.core.scan as scan_mod

    def broken(*a, **k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(scan_mod, "run_scan", broken)
    assert main(["scan", "--no-network"]) == 1
    err = capsys.readouterr().err
    assert "bidoctor scan failed: disk on fire" in err
    assert "Traceback" not in err


def test_ctrl_c_exits_130(monkeypatch):
    import bidoctor.core.scan as scan_mod

    def interrupted(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(scan_mod, "run_scan", interrupted)
    assert main(["scan", "--no-network"]) == 130


def test_scan_output_is_made_while_the_monitor_store_is_open(monkeypatch, isolated_home):
    """The console's "Not checked" lines and --json's coverage ask the store whether the
    monitor has history; printing after it closed called every monitor check unchecked."""
    import bidoctor.core.scan as scan_mod
    from bidoctor.core.paths import Paths
    from bidoctor.monitor.store import Store

    data = Paths.default().data
    data.mkdir(parents=True, exist_ok=True)
    Store(data / "monitor.db", free_bytes=lambda: 10 << 30).close()
    seen = {}

    def fake_scan(inputs, **_):
        seen["store"] = inputs.store
        return "result"

    def fake_print(args, result):
        seen["latest"] = seen["store"].latest_sample_ts()  # raises once the store is closed
        return 0

    monkeypatch.setattr(scan_mod, "run_scan", fake_scan)
    monkeypatch.setattr(cli, "_print_scan", fake_print)
    assert main(["scan", "--no-network"]) == 0
    assert seen["store"] is not None and "latest" in seen


def test_damaged_config_is_reported_not_reset(capsys, isolated_home):
    cfg = isolated_home / "config" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("{broken", "utf-8")
    assert main(["scan", "--no-network", *FIXTURE_ARGS]) == 1
    assert "could not be read" in capsys.readouterr().err
    assert cfg.read_text("utf-8") == "{broken"  # left alone for the user to fix


@pytest.mark.parametrize("name", sorted(PLANNED))
def test_planned_commands_exit_2_with_a_message(name, capsys):
    assert main([name]) == 2
    assert "not available yet" in capsys.readouterr().out


def test_unknown_command_and_bad_arguments_exit_2():
    with pytest.raises(SystemExit) as exc:
        main(["no-such-command"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        main(["scan", "--seconds", "lots"])
    assert exc.value.code == 2


def test_rules_lists_every_rule(capsys):
    from bidoctor.rules.engine import iter_rules

    assert main(["rules"]) == 0
    out = capsys.readouterr().out
    for r in iter_rules():
        assert r.rule_id in out


def test_monitor_status_before_the_first_run(capsys, isolated_home):
    assert main(["monitor", "status"]) == 1
    assert "has not run yet" in capsys.readouterr().out
    assert main(["monitor", "status", "--json"]) == 0
    assert '"alive": false' in capsys.readouterr().out


def test_monitor_status_reads_the_heartbeat(capsys, isolated_home):
    import json
    import time

    data = isolated_home / "data"
    data.mkdir()
    beat = {
        "pid": 1234, "started": time.time() - 600, "updated": time.time(),
        "collectors": {
            "ping": {"runs": 120, "records": 2400, "last_ok": time.time(), "failures_in_a_row": 0},
            "api": {"runs": 3, "records": 0, "last_ok": None, "failures_in_a_row": 3,
                    "last_error": "ApiError: Blue Iris refused the login"},
        },
        "warnings": ["The monitor database was damaged"],
    }  # fmt: skip
    (data / "monitor.heartbeat.json").write_text(json.dumps(beat))
    assert main(["monitor", "status"]) == 0
    out = capsys.readouterr().out
    assert "Monitor: running" in out and "process 1234" in out
    assert "FAILING (3x): ApiError: Blue Iris refused the login" in out
    assert "Warning: The monitor database was damaged" in out


def test_monitor_install_and_uninstall_need_admin(capsys, monkeypatch):
    from bidoctor.monitor import task

    monkeypatch.setattr(task, "is_admin", lambda: False)
    assert main(["monitor", "install", "--yes"]) == 1
    assert main(["monitor", "uninstall"]) == 1
    assert "Administrator rights" in capsys.readouterr().err


def test_open_without_reports_exits_1(capsys):
    assert main(["open"]) == 1
    assert "No report yet" in capsys.readouterr().out


def test_api_probe_without_credentials_exits_1(capsys):
    assert main(["api-probe", "--port", "81"]) == 1
    assert "set-credentials" in capsys.readouterr().out


def test_set_credentials_rejects_empty_input(capsys, monkeypatch):
    import getpass

    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "")
    assert main(["set-credentials", "--user", "someone"]) == 1
    assert "nothing saved" in capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda prompt="": "  ")
    assert main(["set-credentials"]) == 1


def test_discover_on_fixture(capsys):
    assert main(["discover", "--registry", str(FIX / "registry.json"), "--no-logs"]) == 0
    assert "Cameras (8)" in capsys.readouterr().out


# --- pause behaviour used by the Start menu shortcuts -------------------------------


@pytest.fixture
def pauses(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_wait_for_enter", lambda: calls.append(1))
    return calls


def test_pause_waits_after_success_and_failure(pauses):
    assert main(["--pause", "rules"]) == 0
    assert main(["--pause", "open"]) == 1
    assert len(pauses) == 2


def test_pause_on_error_waits_only_after_failure(pauses):
    assert main(["--pause-on-error", "rules"]) == 0
    assert pauses == []
    assert main(["--pause-on-error", "open"]) == 1
    assert pauses == [1]


def test_no_pause_flag_never_waits(pauses):
    main(["rules"])
    main(["open"])
    assert pauses == []


def test_pause_flags_are_exclusive():
    with pytest.raises(SystemExit) as exc:
        main(["--pause", "--pause-on-error", "rules"])
    assert exc.value.code == 2


def test_wait_for_enter_survives_closed_input(monkeypatch):
    def closed(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", closed)
    cli._wait_for_enter()  # must not raise when there is no console input


def test_message_box_shows_output_only_after_failure(monkeypatch, pauses):
    boxes = []
    monkeypatch.setattr(cli, "_message_box", boxes.append)
    assert main(["--message-box", "rules"]) == 0
    assert boxes == [] and pauses == []
    assert main(["--message-box", "open"]) == 1
    assert len(boxes) == 1 and boxes[0].strip()  # what the command printed
    assert pauses == []  # never waits: there is no console to press Enter in


def test_home_option_sets_the_data_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path / "before"))  # put back after the test
    main(["--home", str(tmp_path), "rules"])
    assert cli.os.environ["BIDOCTOR_HOME"] == str(tmp_path)


def test_the_global_home_option_also_works_for_monitor_run():
    args = build_parser().parse_args(["--home", "X", "monitor", "run"])
    assert args.home == "X" and args.run_home is None
    args = build_parser().parse_args(["monitor", "run", "--home", "Y"])  # the scheduled task
    assert args.run_home == "Y"


def test_message_box_also_shows_bad_arguments(monkeypatch, pauses):
    boxes = []
    monkeypatch.setattr(cli, "_message_box", boxes.append)
    assert main(["--message-box", "no-such-command"]) == 2
    assert len(boxes) == 1 and "invalid choice" in boxes[0]


def test_app_needs_an_administrator(monkeypatch, capsys):
    from bidoctor.monitor import task

    monkeypatch.setattr(task, "is_admin", lambda: False)
    assert main(["app", "--no-open"]) == 1
    assert "administrators" in capsys.readouterr().err
