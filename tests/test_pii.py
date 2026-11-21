"""Tests for the personal-data scanner.

Sample values are assembled at runtime so this file itself never contains a
literal that the scanner (and the pre-commit hook) would flag.
"""

import pytest

from bidoctor.core.pii import mask, scan_bytes, scan_text

AT = "@"
REAL_EMAIL = "someone" + AT + "gmail.com"
LAN_IP = ".".join(["192", "168", "7", "42"])
PUBLIC_IP = ".".join(["93", "184", "216", "34"])
REAL_MAC = ":".join(["7C", "F1", "7E", "11", "22", "33"])
HOSTNAME = "DESKTOP-" + "AB12CD3"
GH_TOKEN = "gh" + "p_" + "a" * 36


def categories(text, **kw):
    return [f.category for f in scan_text(text, **kw)]


@pytest.mark.parametrize(
    ("text", "category"),
    [
        (f"contact {REAL_EMAIL}", "email"),
        (f"camera at {LAN_IP}:554", "ip-address"),
        (f"external {PUBLIC_IP}", "ip-address"),
        (f"mac {REAL_MAC}", "mac-address"),
        (f"mac {REAL_MAC.replace(':', '-')}", "mac-address"),
        (f"host {HOSTNAME}", "windows-hostname"),
        (f"token {GH_TOKEN}", "github-token"),
        ("-----BEGIN OPENSSH " + "PRIVATE KEY-----", "private-key"),
        ("ssh-ed25519 " + "AAAA" + "C3NzaC1lZDI1NTE5AAAAIA" * 2, "ssh-public-key"),
    ],
)
def test_detects(text, category):
    assert category in categories(text)


@pytest.mark.parametrize(
    "text",
    [
        "user" + AT + "example.com",
        "admin" + AT + "cams.example",
        "camera 192.0.2.10 and 198.51.100.7 and 203.0.113.250",
        "localhost 127.0.0.1, any 0.0.0.0, ping 1.1.1.1",
        "doc mac 00:00:5E:00:53:01",
        "five-part version 1.2.3.4.5",
        "not an address 999.300.1.1",
        "plain text with no personal data",
    ],
)
def test_allows_documentation_values(text):
    assert scan_text(text) == []


def test_version_context_is_not_an_address():
    v = ".".join(["6", "1", "4", "2"])
    assert scan_text(f"Version {v} is now available") == []
    assert scan_text(f"Restarted after unexpected shutdown ({v}/1500/240)") == []
    assert categories(f"camera {v} online") == ["ip-address"]


def test_version_needs_allowlist():
    line = "Blue Iris " + ".".join(["6", "0", "9", "17"])
    assert categories(line) == ["ip-address"]
    assert scan_text(line, allowlist=["6.0.9.17"]) == []  # pii-allow


def test_blocklist_case_insensitive():
    findings = scan_text("Server name MyHouseNVR here", blocklist=["myhousenvr"])
    assert [f.category for f in findings] == ["blocklist"]


def test_allow_marker_skips_line():
    assert scan_text(f"{LAN_IP}  # pii-allow") == []


def test_findings_are_masked():
    (finding,) = scan_text(f"x {REAL_EMAIL}")
    assert REAL_EMAIL not in str(finding)
    assert finding.masked == mask(REAL_EMAIL)
    assert finding.line == 1


def test_mask_short_values():
    assert mask("abc") == "***"
    assert mask("abcdef") == "ab**ef"


def test_binary_checked_against_blocklist_only():
    data = b"\x00\x01" + LAN_IP.encode() + b"secretname"
    assert scan_bytes(data, "f.bin") == []
    assert [f.category for f in scan_bytes(data, "f.bin", blocklist=["SecretName"])] == [
        "blocklist"
    ]


def test_line_numbers():
    text = "ok\nok\n" + REAL_EMAIL
    assert scan_text(text)[0].line == 3
