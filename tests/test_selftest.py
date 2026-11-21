import json
import sys

import pytest

from bidoctor.cli.main import main
from bidoctor.core import selftest
from bidoctor.core.paths import Paths
from bidoctor.core.selftest import (
    SID_ADMINS,
    SID_SYSTEM,
    AclInfo,
    acl_problems,
    overall,
    parse_acl_json,
    run_selftest,
)

GOOD_ACL = AclInfo(True, frozenset({SID_SYSTEM, SID_ADMINS}), frozenset())
USERS = "S-1-5-32-545"


def by_name(checks):
    return {c.name: c for c in checks}


def test_paths_default_uses_env(monkeypatch, tmp_path):
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path))
    p = Paths.default()
    assert p.root == tmp_path
    assert p.secret == tmp_path / "secret"
    p.ensure()
    assert all(d.is_dir() for d in p.subdirs().values())


def test_paths_default_program_data(monkeypatch):
    monkeypatch.delenv("BIDOCTOR_HOME", raising=False)
    monkeypatch.setenv("PROGRAMDATA", r"D:\PD")
    assert str(Paths.default().root).endswith("bi-doctor")
    assert "PD" in str(Paths.default().root)


def test_missing_install(tmp_path):
    checks = run_selftest(Paths(tmp_path / "nope"), acl_reader=lambda p: GOOD_ACL, admin=True)
    assert by_name(checks)["data folder"].status == selftest.FAIL
    assert overall(checks) == selftest.FAIL


def test_healthy_install(tmp_path):
    paths = Paths(tmp_path)
    paths.ensure()
    checks = run_selftest(paths, acl_reader=lambda p: GOOD_ACL, admin=True)
    named = by_name(checks)
    assert named["permissions"].status == selftest.OK
    assert named["secret folder"].status == selftest.OK
    if sys.platform == "win32":
        assert overall(checks) == selftest.OK


def test_not_elevated_is_warning(tmp_path):
    paths = Paths(tmp_path)
    paths.ensure()
    checks = run_selftest(paths, acl_reader=lambda p: GOOD_ACL, admin=False)
    assert by_name(checks)["elevated"].status == selftest.WARN


def test_bad_acl_fails(tmp_path):
    paths = Paths(tmp_path)
    paths.ensure()
    bad = AclInfo(False, frozenset({SID_SYSTEM, SID_ADMINS, USERS}), frozenset())
    checks = run_selftest(paths, acl_reader=lambda p: bad, admin=True)
    detail = by_name(checks)["permissions"].detail
    assert by_name(checks)["permissions"].status == selftest.FAIL
    assert "inherits" in detail and USERS in detail


def test_acl_reader_error_is_warning(tmp_path):
    paths = Paths(tmp_path)
    paths.ensure()

    def boom(_):
        raise OSError("denied")

    checks = run_selftest(paths, acl_reader=boom, admin=True)
    assert by_name(checks)["permissions"].status == selftest.WARN


def test_acl_problems():
    assert acl_problems(GOOD_ACL) == []
    only_system = AclInfo(True, frozenset({SID_SYSTEM}), frozenset())
    assert "does not grant access to " + SID_ADMINS in acl_problems(only_system)


def test_parse_acl_json_single_rule_and_list():
    single = json.dumps({"protected": True, "rules": {"sid": SID_SYSTEM, "type": "Allow"}})
    assert parse_acl_json(single).allow_sids == {SID_SYSTEM}
    many = json.dumps(
        {
            "protected": False,
            "rules": [
                {"sid": SID_SYSTEM, "type": "Allow"},
                {"sid": USERS, "type": "Deny"},
            ],
        }
    )
    info = parse_acl_json(many)
    assert not info.protected
    assert info.deny_sids == {USERS}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_read_acl_windows_on_temp_dir(tmp_path):
    info = selftest.read_acl_windows(tmp_path)
    assert info.allow_sids  # temp folders always grant someone access


def test_cli_selftest_json(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path / "missing"))
    assert main(["selftest", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["result"] == "fail"
    assert any(c["name"] == "data folder" for c in data["checks"])


def test_cli_planned_command(capsys):
    assert main(["scan"]) == 2
    assert "planned for version 0.1" in capsys.readouterr().out


def test_cli_pause_on_error(monkeypatch, capsys):
    prompts = []
    monkeypatch.setattr("builtins.input", lambda msg="": prompts.append(msg) or "")
    main(["--pause-on-error", "scan"])
    assert prompts
    prompts.clear()
    main(["--pause-on-error"])
    assert not prompts
