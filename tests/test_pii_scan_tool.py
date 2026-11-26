"""Tests for tools/pii_scan.py, including the git pre-commit hook end to end."""

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import pii_scan  # noqa: E402

AT = "@"
SECRET_NAME = "zq" + "housenvr" + "77"


def test_scan_paths_and_zip(tmp_path):
    clean = tmp_path / "clean.txt"
    clean.write_text("camera 192.0.2.5\n", encoding="utf-8")
    dirty = tmp_path / "dirty.txt"
    dirty.write_text("mail me " + "a" + AT + "gmail.com\n", encoding="utf-8")

    assert pii_scan.scan_paths([str(clean)], [], []) == []
    assert [f.category for f in pii_scan.scan_paths([str(dirty)], [], [])] == ["email"]

    archive = tmp_path / "release.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.write(clean, "pkg/clean.txt")
        zf.writestr("pkg/notes.txt", f"server {SECRET_NAME}\n")
    found = pii_scan.scan_zip(archive, [SECRET_NAME], [])
    assert [f.category for f in found] == ["blocklist"]
    assert "notes.txt" in found[0].source


def test_archives_inside_the_release_zip_are_scanned(tmp_path):
    import io

    wheel = io.BytesIO()
    with zipfile.ZipFile(wheel, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bidoctor/build.json", f'{{"host": "{SECRET_NAME}"}}')
    archive = tmp_path / "release.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("bi-doctor-0.2.0/bi_doctor-0.2.0-py3-none-any.whl", wheel.getvalue())
    found = pii_scan.scan_zip(archive, [SECRET_NAME], [])
    assert [f.category for f in found] == ["blocklist"]
    assert found[0].source.endswith(".whl!bidoctor/build.json")


def test_message_mode(tmp_path, capsys):
    msg = tmp_path / "COMMIT_EDITMSG"
    msg.write_text("Fix camera at " + ".".join(["10", "1", "2", "3"]) + "\n", encoding="utf-8")
    assert pii_scan.main(["--message", str(msg)]) == 1
    msg.write_text("Fix camera parser\n", encoding="utf-8")
    assert pii_scan.main(["--message", str(msg)]) == 0


GIT = shutil.which("git")


@pytest.mark.skipif(GIT is None, reason="git not installed")
def test_pre_commit_hook_blocks_blocklisted_content(tmp_path):
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    (repo / "src").mkdir()
    shutil.copy(ROOT / "tools" / "pii_scan.py", repo / "tools" / "pii_scan.py")
    shutil.copytree(ROOT / "src" / "bidoctor", repo / "src" / "bidoctor")
    shutil.copytree(ROOT / ".githooks", repo / ".githooks")
    (repo / "private-blocklist.txt").write_text(SECRET_NAME + "\n", encoding="utf-8")

    def git(*args, check=True):
        return subprocess.run(
            [GIT, "-C", str(repo), *args], capture_output=True, text=True, check=check
        )

    git("init", "-q")
    git("config", "user.name", "Test")
    git("config", "user.email", "test" + AT + "example.com")
    git("config", "core.hooksPath", ".githooks")
    git("config", "commit.gpgsign", "false")

    # Point both hooks at the interpreter running the tests (no .venv in the temp repo).
    env_py = Path(sys.executable).as_posix()
    script = '"$(git rev-parse --show-toplevel)/tools/pii_scan.py"'
    for name, args in (("pre-commit", "--staged"), ("commit-msg", '--message "$1"')):
        (repo / ".githooks" / name).write_text(
            f'#!/bin/sh\nexec "{env_py}" {script} {args}\n', encoding="utf-8", newline="\n"
        )

    (repo / "notes.txt").write_text(f"my server is {SECRET_NAME}\n", encoding="utf-8")
    git("add", "notes.txt")
    blocked = git("commit", "-q", "-m", "add notes", check=False)
    assert blocked.returncode != 0
    assert "blocklist" in blocked.stderr
    assert SECRET_NAME not in blocked.stderr  # value is masked

    (repo / "notes.txt").write_text("my server is cam-1\n", encoding="utf-8")
    git("add", "notes.txt")
    ok = git("commit", "-q", "-m", "add notes", check=False)
    assert ok.returncode == 0, ok.stderr
