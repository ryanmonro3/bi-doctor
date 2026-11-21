import pytest

from bidoctor import __version__
from bidoctor.cli.main import main


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert f"bi-doctor {__version__}" in capsys.readouterr().out


def test_no_command_prints_help(capsys):
    assert main([]) == 0
    assert "usage: bidoctor" in capsys.readouterr().out
