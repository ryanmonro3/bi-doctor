"""Detection of personal data and secrets in text.

Used by the git pre-commit hook, CI and the release check to make sure that
nothing identifying a real installation (emails, IP addresses, MAC addresses,
Windows hostnames, tokens, keys) ends up in the repository or a release.

Standard library only. Matches are reported with the matched value masked, so
running the scanner in a public CI log never re-publishes what it found.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

# Lines containing this marker are skipped. Use sparingly and only for
# synthetic values that the scanner cannot tell apart from real ones.
ALLOW_MARKER = "pii-allow"

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.]*\d)")
_MAC = re.compile(r"(?<![0-9A-Fa-f:-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:-])")
_HOSTNAME = re.compile(r"\b(?:DESKTOP|LAPTOP)-[A-Z0-9]{7}\b|\bWIN-[A-Z0-9]{11}\b")
# user:password@ in a URL, e.g. rtsp://admin:secret@camera/. The host decides whether it is
# a documentation example (192.0.2.x, example.com) or real.
_URL_CREDS = re.compile(
    r"\b[a-z][a-z0-9+.-]*://([^\s/:@<>{}]+):([^\s/@<>{}]+)@([^\s/:?#{}<>$]+)", re.I
)
# A Windows profile folder names its user: C:\Users\<name>\...
_USER_PATH = re.compile(r"\b[A-Za-z]:[\\/]+Users[\\/]+([^\\/\s\"'<>%{}*]+)", re.I)
_GENERIC_USERS = {"public", "default", "default user", "all users", "user", "username",
                  "you", "x", "name", "me", "admin", "administrator", "runneradmin"}  # fmt: skip
_SECRETS = [
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("github-token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("aws-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("ssh-public-key", re.compile(r"\bssh-(?:ed25519|rsa|dss) AAAA[0-9A-Za-z+/=]{20,}")),
    ("ssh-public-key", re.compile(r"\becdsa-sha2-nistp\d+ AAAA[0-9A-Za-z+/=]{20,}")),
]

# Domains reserved for documentation and testing (RFC 2606 / RFC 6761).
_ALLOWED_EMAIL_DOMAINS = ("example.com", "example.org", "example.net")
_ALLOWED_EMAIL_SUFFIXES = (".example", ".test", ".invalid", ".localhost")
_ALLOWED_HOSTS = ("example.com", "example.org", "example.net", ".example", ".test", ".invalid",
                  "localhost", "camera", "host")  # fmt: skip

# Well-known public resolvers that are legitimate defaults (e.g. internet ping target).
_ALLOWED_PUBLIC_IPS = {"1.1.1.1", "1.0.0.1", "8.8.8.8", "8.8.4.4", "9.9.9.9"}
_DOC_NETS = [
    ipaddress.ip_network(n)
    for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "127.0.0.0/8")
]
_SPECIAL_IPS = {"0.0.0.0", "255.255.255.255"}  # noqa: S104 - compared, never bound

# Documentation MAC range (RFC 7042): 00-00-5E-00-53-00 to 00-00-5E-00-53-FF.
_DOC_MAC_PREFIX = "00005e0053"


@dataclass(frozen=True)
class Finding:
    """One suspected piece of personal data or secret."""

    source: str
    line: int
    category: str
    masked: str

    def __str__(self) -> str:
        return f"{self.source}:{self.line}: {self.category}: {self.masked}"


def mask(value: str) -> str:
    """Mask a value so it can be printed without disclosing it."""
    if len(value) <= 4:
        return "*" * len(value)
    return value[:2] + "*" * (len(value) - 4) + value[-2:]


def _email_allowed(addr: str) -> bool:
    domain = addr.rsplit("@", 1)[1].lower()
    return domain in _ALLOWED_EMAIL_DOMAINS or domain.endswith(_ALLOWED_EMAIL_SUFFIXES)


def _ip_allowed(text: str) -> bool:
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return True  # e.g. 999.1.1.1 is not an address
    if text in _ALLOWED_PUBLIC_IPS or text in _SPECIAL_IPS:
        return True
    return any(ip in net for net in _DOC_NETS)


def _looks_like_version(m: re.Match) -> bool:
    """Dotted numbers written as a software version, e.g. 'Version 6.1.4.2' or '(6.0.9.17/'."""
    before = m.string[max(0, m.start() - 9) : m.start()].lower()
    after = m.string[m.end() : m.end() + 1]
    if "version" in before:
        return True
    # "(6.0.9.17/" in Blue Iris log lines. Only single-digit first parts, so that a real
    # address in brackets, such as "(203.0.113.9)" with a real address, is still reported.
    single = len(m.group().split(".")[0]) == 1
    return single and (before.endswith("(") or after == "/")


def _mac_allowed(text: str) -> bool:
    return re.sub(r"[:-]", "", text).lower().startswith(_DOC_MAC_PREFIX)


def load_list(path: Path | None) -> list[str]:
    """Load a blocklist/allowlist file: one entry per line, '#' comments."""
    if path is None or not path.is_file():
        return []
    entries = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        entry = raw.strip()
        if entry and not entry.startswith("#"):
            entries.append(entry)
    return entries


def scan_text(
    text: str,
    source: str = "<text>",
    blocklist: Iterable[str] = (),
    allowlist: Iterable[str] = (),
) -> list[Finding]:
    """Scan text and return findings.

    blocklist: case-insensitive substrings that must never appear (private list).
    allowlist: exact tokens that are known to be harmless (e.g. version numbers
    that look like IPv4 addresses).
    """
    blocked = [b.lower() for b in blocklist if b]
    allowed = set(allowlist)
    findings: list[Finding] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if ALLOW_MARKER in line:
            continue
        findings.extend(_scan_line(line, source, lineno, blocked, allowed))
    return findings


def _scan_line(
    line: str, source: str, lineno: int, blocked: list[str], allowed: set[str]
) -> Iterator[Finding]:
    def hit(category: str, value: str) -> Finding:
        return Finding(source, lineno, category, mask(value))

    lower = line.lower()
    for entry in blocked:
        if entry in lower:
            start = lower.index(entry)
            yield hit("blocklist", line[start : start + len(entry)])
    for m in _EMAIL.finditer(line):
        if m.group() not in allowed and not _email_allowed(m.group()):
            yield hit("email", m.group())
    for m in _IPV4.finditer(line):
        if m.group() in allowed or _ip_allowed(m.group()) or _looks_like_version(m):
            continue
        yield hit("ip-address", m.group())
    for m in _MAC.finditer(line):
        if m.group() not in allowed and not _mac_allowed(m.group()):
            yield hit("mac-address", m.group())
    for m in _HOSTNAME.finditer(line):
        if m.group() not in allowed:
            yield hit("windows-hostname", m.group())
    for m in _URL_CREDS.finditer(line):
        host = m.group(3).lower()
        if not (_ip_allowed(host) if _IPV4.fullmatch(host) else host.endswith(_ALLOWED_HOSTS)):
            yield hit("url-credentials", m.group())
    for m in _USER_PATH.finditer(line):
        if m.group(1).lower() not in _GENERIC_USERS and m.group(1) not in allowed:
            yield hit("user-folder", m.group())
    for category, pattern in _SECRETS:
        for m in pattern.finditer(line):
            yield hit(category, m.group())


def is_binary(data: bytes) -> bool:
    """Heuristic: treat data containing NUL bytes as binary."""
    return b"\x00" in data[:8192]


def scan_bytes(
    data: bytes,
    source: str,
    blocklist: Iterable[str] = (),
    allowlist: Iterable[str] = (),
) -> list[Finding]:
    """Scan raw file content; binary content is checked against the blocklist only."""
    if is_binary(data):
        text = data.decode("latin-1")
        blocked = [b.lower() for b in blocklist if b]
        lower = text.lower()
        return [Finding(source, 0, "blocklist", mask(entry)) for entry in blocked if entry in lower]
    return scan_text(data.decode("utf-8", errors="replace"), source, blocklist, allowlist)
