"""Which build is installed: build.json written by build-release.ps1."""

from bidoctor import __version__, build
from bidoctor.report.findings_html import render


def test_describe_a_release_build():
    info = {"commit": "6a39730", "dirty": False, "built": "2026-11-22T17:05:00.0000000Z"}
    assert build.describe(info) == f"{__version__} (build 6a39730, 2026-11-22)"


def test_describe_a_build_with_uncommitted_changes():
    info = {"commit": "6a39730", "dirty": True, "built": "2026-11-22T17:05:00Z"}
    assert build.describe(info) == f"{__version__} (build 6a39730+changes, 2026-11-22)"


def test_describe_without_a_build_file_or_git():
    assert build.describe({}, use_installed=False) == f"{__version__} (source)"
    assert build.describe({"commit": None, "dirty": False}) == f"{__version__} (source)"


def test_source_checkout_has_no_build_file():
    # build.json only exists inside a built wheel; it is deleted after the build.
    assert build.build_info() is None


def test_report_shows_the_build():
    data = {"bi_doctor": "0.1.0", "bi_doctor_build": {"commit": "6a39730", "dirty": True}}
    assert "with bi-doctor 0.1.0 (build 6a39730+changes)." in render(data)
    assert "with bi-doctor 0.1.0." in render({"bi_doctor": "0.1.0", "bi_doctor_build": None})
